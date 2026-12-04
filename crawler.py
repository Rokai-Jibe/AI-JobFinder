import asyncio, re, json, html as html_lib
from collections import defaultdict
from contextvars import ContextVar
from urllib.parse import urljoin, urlparse
import httpx
from bs4 import BeautifulSoup

from jobfinder import netguard, polite
from jobfinder.browser import close_browser, launch_browser
from jobfinder.config import get_settings

CAREER_WORDS = re.compile(r"karriere|careers?|jobs?\b|stellenangebote|offene[-_ ]?stellen|stellen|ausbildung|bewerbung|arbeiten[-_ ]?bei|vacancies|vacanc|join[-_ ]?us|work[-_ ]?with[-_ ]?us", re.I)
DETAIL_WORDS = re.compile(r"job|stelle|position|vacanc|ausschreibung|projekt|ingenieur|leiter|manager|techniker", re.I)
PRIORITY     = re.compile(r"projekt|leit|manager|ingenieur|techni|koordinat|lead", re.I)
ATS_HOSTS    = re.compile(r"personio|softgarden|successfactors|workday|smartrecruiters|onlyfy|dvinci|"
                          r"rexx|recruitee|greenhouse|lever\.co|join\.com|concludis|umantis|jobbase|prescreen|onlyfy|"
                          r"haufe|kenjo|heyrecruit|coveto|perbit|talention|^jobs\.|^karriere\.|^career", re.I)
BLOCKED      = re.compile(r"linkedin|xing|facebook|instagram|youtube|twitter|stepstone|indeed|kununu|google", re.I)
JS_HINTS     = re.compile(r"enable javascript|javascript aktivieren|javascript is required|javascript einschalten", re.I)

def visible_text(html, limit=15000):
    s = BeautifulSoup(html, "html.parser")
    for t in s(["script", "style", "nav", "footer", "noscript", "svg"]):
        t.decompose()
    return re.sub(r"\s+", " ", s.get_text(" ")).strip()[:limit]

def site(host):
    return ".".join(host.lower().split(".")[-2:])

def _contains_job_array(value, depth=0):
    if depth > 5: return False
    if isinstance(value, list):
        return bool(value) and any(isinstance(x, dict) and any(k in x for k in ("title", "name", "jobTitle", "position")) for x in value[:20])
    if isinstance(value, dict):
        for k, v in value.items():
            if re.search(r"jobs?|stellen|offers?|results?|items|vacanc|positions|records", str(k), re.I) and isinstance(v, list): return True
            if isinstance(v, (dict, list)) and _contains_job_array(v, depth+1): return True
    return False


def extract_job_links(html, base, limit=160):
    """Compact, de-duplicated title/URL pairs from actual listing anchors."""
    soup = BeautifulSoup(html or "", "html.parser")
    found, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = a.get("href", "").strip()
        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        if not href or href.startswith(("#", "javascript:", "mailto:")) or not title: continue
        url = urljoin(base, href).split("#", 1)[0]
        if not re.match(r"^https?://", url, re.I) or not (DETAIL_WORDS.search(title + " " + url) or CAREER_WORDS.search(url)): continue
        key = url.casefold()
        if key in seen: continue
        seen.add(key); found.append({"title": title[:220], "url": url})
        if len(found) >= limit: break
    return found


def _json_job_lines(data, limit=250):
    """Extract relevant title/URL records recursively from captured API JSON."""
    rows=[]
    def walk(v, depth=0):
        if depth>7 or len(rows)>=limit:return
        if isinstance(v, dict):
            title=next((v.get(k) for k in ("title","jobTitle","name","positionTitle","label","externalTitle") if isinstance(v.get(k),str) and v.get(k).strip()),None)
            url=next((v.get(k) for k in ("url","applyUrl","jobUrl","link","absoluteUrl","jobDetailPageUrl","jobPostingUrl") if isinstance(v.get(k),str) and v.get(k).strip()),None)
            if title and (url or any(k in v for k in ("id","jobId","location"))): rows.append({"title":title[:220],"url":url or ""})
            else:
                for x in v.values():
                    if isinstance(x,(dict,list)):walk(x,depth+1)
        elif isinstance(v,list):
            for x in v:walk(x,depth+1)
    walk(data)
    # Common SuccessFactors payload fields are often nested under jobPosting.
    def normalize(v, depth=0):
        if depth > 8 or len(rows) >= limit: return
        if isinstance(v, dict):
            title = next((v.get(k) for k in ("title", "jobTitle", "name", "positionTitle", "label", "externalTitle") if isinstance(v.get(k), str) and v.get(k).strip()), None)
            url = next((v.get(k) for k in ("url", "applyUrl", "jobUrl", "link", "absoluteUrl", "jobPostingUrl") if isinstance(v.get(k), str) and v.get(k).strip()), None)
            if title and url:
                rows.append({"title": title[:220], "url": url})
                return
            for child in v.values():
                if isinstance(child, (dict, list)): normalize(child, depth+1)
        elif isinstance(v, list):
            for child in v: normalize(child, depth+1)
    normalize(data)
    unique=[]; seen=set()
    for row in rows:
        key=(row.get("url") or row.get("title") or "").casefold()
        if key and key not in seen: seen.add(key); unique.append(row)
    return unique[:limit]


def extract_listing_jobs(html, base, json_data=(), limit=1500):
    """Extract compact vacancy records from listing cards and structured API payloads."""
    soup = BeautifulSoup(html or "", "html.parser")
    rows, seen = [], set()
    def add(title, url, location=""):
        title = re.sub(r"\s+", " ", str(title or "")).strip()[:220]
        url = urljoin(base, str(url or "").strip()).split("#", 1)[0] if url else ""
        if not title or not url or not re.match(r"^https?://", url, re.I): return
        if not (DETAIL_WORDS.search(title) or re.search(r"/job|/stellen|/vacanc|/position|/details?/|/j/karriere/offene-stellen/|jobid|jobposting", url, re.I)): return
        key = url.casefold()
        if key in seen: return
        seen.add(key); rows.append({"title": title, "url": url, "location": re.sub(r"\s+", " ", str(location or "")).strip()[:180]})
    for a in soup.find_all("a", href=True):
        title = a.get_text(" ", strip=True)
        if not title: title = a.get("aria-label", "") or a.get("title", "")
        href = a.get("href", "")
        if not (DETAIL_WORDS.search(title) or re.search(r"/job|/stellen|/vacanc|/position", href, re.I)): continue
        card = a
        for _ in range(4):
            if card.parent is None: break
            card = card.parent
            if card.name in ("article", "li") or card.get("class") or card.get("data-job-id"): break
        text = card.get_text(" ", strip=True)
        location = ""
        loc = card.select_one('[class*=location i], [data-testid*=location i], [class*=ort i]')
        if loc: location = loc.get_text(" ", strip=True)
        if not location and text != title: location = text.replace(title, "", 1)[:180]
        add(title, href, location)
        if len(rows) >= limit: break
    for data in json_data:
        # Liebherr publishes canonical listing records in Next.js hydration data. Avoid
        # treating unrelated navigation/facet arrays as jobs; hydrate only jlpData.jobs.
        def visit_liebherr(value, depth=0):
            if depth > 8 or len(rows) >= limit: return
            if isinstance(value, dict):
                hydration = value.get("hydrationData")
                if isinstance(hydration, dict):
                    jlp = hydration.get("jlpData")
                    if isinstance(jlp, dict) and isinstance(jlp.get("jobs"), list):
                        for job in jlp["jobs"]:
                            if not isinstance(job, dict): continue
                            city = job.get("city")
                            location = city.get("label") or city.get("name") or "" if isinstance(city, dict) else city or ""
                            add(job.get("title") or job.get("externalTitle"),
                                job.get("jobDetailPageUrl") or job.get("url"), location)
                            if len(rows) >= limit: break
                        return
                for child in value.values():
                    if isinstance(child, (dict, list)): visit_liebherr(child, depth+1)
            elif isinstance(value, list):
                for child in value:
                    if isinstance(child, (dict, list)): visit_liebherr(child, depth+1)
        before_liebherr = len(rows)
        visit_liebherr(data)
        # Generic recursive extraction sees unrelated Next.js navigation/facet labels.
        # The jlpData.jobs rows above are canonical; skip the generic walker if present.
        def has_liebherr_jobs(value, depth=0):
            if depth > 8: return False
            if isinstance(value, dict):
                hydration=value.get("hydrationData")
                if isinstance(hydration,dict) and isinstance(hydration.get("jlpData"),dict) and isinstance(hydration["jlpData"].get("jobs"),list): return True
                return any(has_liebherr_jobs(v,depth+1) for v in value.values() if isinstance(v,(dict,list)))
            if isinstance(value,list): return any(has_liebherr_jobs(v,depth+1) for v in value if isinstance(v,(dict,list)))
            return False
        if has_liebherr_jobs(data):
            # The server-rendered cards/navigation are also anchors, but not vacancies.
            # Keep only the canonical individual-job URLs associated with this payload.
            rows[:] = [row for row in rows if re.search(r"/de-[^/]+/j/karriere/offene-stellen/", row["url"], re.I)]
            seen.clear()
            seen.update(row["url"].casefold() for row in rows)
            continue
        # Other JSON-backed portals use the generic field-name extractor.
        if len(rows) == before_liebherr:
            for row in _json_job_lines(data, limit=limit):
                url = row.get("url") or row.get("absoluteUrl") or row.get("applyUrl") or row.get("jobDetailPageUrl")
                location = next((str(v) for k,v in row.items() if re.search(r"location|city|ort", str(k), re.I) and isinstance(v,(str,int))), "")
                if not location:
                    city = row.get("city")
                    if isinstance(city, dict): location = str(city.get("label") or city.get("name") or "")
                add(row.get("title"), url, location)
                if len(rows) >= limit: break
    return rows[:limit]

def _next_listing_url(html, current, jobs):
    soup = BeautifulSoup(html or "", "html.parser")
    from urllib.parse import parse_qsl, urlencode, urlunparse
    def carry_query(target):
        # Preserve active search facets/country when portal pagination anchors omit them.
        src, dst = urlparse(current), urlparse(target)
        if src.netloc.casefold() == dst.netloc.casefold() and src.path == dst.path:
            merged = dict(parse_qsl(src.query, keep_blank_values=True))
            merged.update(dict(parse_qsl(dst.query, keep_blank_values=True)))
            return urlunparse(dst._replace(query=urlencode(list(merged.items()), doseq=True)))
        return target
    for a in reversed(soup.find_all("a", href=True)):
        label = " ".join([a.get_text(" ", strip=True), str(a.get("aria-label", "")), " ".join(a.get("rel", [])) if isinstance(a.get("rel", []), list) else str(a.get("rel", ""))])
        if a.get("rel") == "next" or re.search(r"^(next|weiter|nächste|vor|›|»|→)$", label.strip(), re.I):
            target = urljoin(current, a["href"]).split("#", 1)[0]
            # Pagination anchors on Liebherr omit active search filters and country.
            # Carry forward all current query parameters except those explicitly set by
            # the destination (normally p), otherwise page 2 silently becomes unfiltered.
            return carry_query(target)
    parsed = urlparse(current)
    from urllib.parse import parse_qsl, urlencode, urlunparse
    params = parse_qsl(parsed.query, keep_blank_values=True)
    keys = {k.casefold(): k for k, _ in params}
    known = next((keys[k] for k in ("startrow", "offset", "page", "p", "pagenumber", "pageindex") if k in keys), None)
    if known and jobs:
        values = dict(params)
        try: current_value = int(values[known] or 0)
        except ValueError: current_value = 0
        if known.casefold() in ("page", "p", "pagenumber", "pageindex"): next_value = current_value + 1
        else: next_value = current_value + len(jobs)
        values[known] = str(next_value)
        return urlunparse(parsed._replace(query=urlencode(list(values.items()))) )
    # SuccessFactors commonly exposes next-page links with startrow=25 even when
    # the first page URL omits startrow entirely.
    startrow_links = []
    for a in soup.find_all("a", href=True):
        target = urljoin(current, a["href"])
        target_params = dict(parse_qsl(urlparse(target).query, keep_blank_values=True))
        startrow_key = next((k for k in target_params if k.casefold() == "startrow"), None)
        if startrow_key and target != current:
            try: startrow_links.append((int(target_params[startrow_key]), target))
            except (TypeError, ValueError): pass
    if startrow_links:
        return carry_query(min(startrow_links)[1])
    # Some portals use cursor/page controls not explicitly labelled by rel=next.
    numbered=[]
    current_page = 1
    try:
        current_page = int(dict(params).get(keys.get("p", "p"), "1") or 1)
    except (TypeError, ValueError):
        pass
    for a in soup.find_all("a", href=True):
        label = " ".join((a.get_text(" ", strip=True), str(a.get("aria-label", ""))))
        target = urljoin(current, a["href"])
        target_q = dict(parse_qsl(urlparse(target).query, keep_blank_values=True))
        target_p = target_q.get("p") or target_q.get("page")
        if target_p and target != current:
            try:
                n = int(target_p)
                if n > current_page: numbered.append((n, target))
            except ValueError:
                pass
        elif label.isdigit() and target != current:
            numbered.append((int(label), target))
        else:
            match = re.search(r"(?:seite|page)\s+(\d+)", label, re.I)
            if match and target != current: numbered.append((int(match.group(1)), target))
    if numbered:
        higher=[pair for pair in numbered if pair[0] > current_page]
        if higher: return carry_query(min(higher)[1])
    return None


class Crawler:
    def __init__(self, use_browser=True):
        self.use_browser = use_browser
        self.browser = None
        # Crawl diagnostics are task-local: concurrent firm tasks must not overwrite each other.
        self._last_fetch_error = ContextVar(f"fetch_error_{id(self)}", default=None)
        self._last_career_status = ContextVar(f"career_status_{id(self)}", default="unknown")
        self._last_career_error = ContextVar(f"career_error_{id(self)}", default="")
        self._last_career_url = ContextVar(f"career_url_{id(self)}", default="")
        self._render_json = ContextVar(f"render_json_{id(self)}", default=[])

    @property
    def last_fetch_error(self): return self._last_fetch_error.get()
    @last_fetch_error.setter
    def last_fetch_error(self, value): self._last_fetch_error.set(value)
    @property
    def last_career_status(self): return self._last_career_status.get()
    @last_career_status.setter
    def last_career_status(self, value): self._last_career_status.set(value)
    @property
    def last_career_error(self): return self._last_career_error.get()
    @last_career_error.setter
    def last_career_error(self, value): self._last_career_error.set(value)
    @property
    def last_career_url(self): return self._last_career_url.get()
    @last_career_url.setter
    def last_career_url(self, value): self._last_career_url.set(value)

    async def start(self):
        # Client protégé (SSRF) + politesse (robots.txt, délai par domaine partagé) : aucune requête n'échappe à ces deux contrôles.
        self.http = netguard.make_client(timeout=httpx.Timeout(35, connect=10), follow_redirects=True)
        self.gate = polite.PoliteGate(self.http)
        self.max_bytes = get_settings().max_response_bytes
        self.bsem = asyncio.Semaphore(3)            # max. 3 Browser-Tabs gleichzeitig
        self.domain_semaphores = defaultdict(lambda: asyncio.Semaphore(2))
        if self.use_browser:
            try:
                from playwright.async_api import async_playwright
                self._pw = await async_playwright().start()
                self.browser, self._proxy = await launch_browser(self._pw)
            except Exception as e:
                print("⚠ Playwright nicht verfügbar – nur einfacher Crawler:", e)

    async def stop(self):
        await self.http.aclose()
        if self.browser:
            await close_browser(self.browser, getattr(self, "_proxy", None))
            await self._pw.stop()

    async def _render(self, url):
        """Render SPA career pages; capture internal JSON/XHR and trigger common lazy pagination."""
        async with self.bsem:
            ctx = await self.browser.new_context(locale="de-DE", user_agent=polite.user_agent() + " Chromium")
            await netguard.guard_context(ctx)
            page = await ctx.new_page()
            captured = []
            async def on_response(response):
                try:
                    ctype = response.headers.get("content-type", "")
                    if "json" in ctype.lower() or re.search(r"api|job|career|vacanc", response.url, re.I):
                        if "json" in ctype.lower():
                            body = await response.text()
                            if body and len(body) < 2_000_000:
                                try:
                                    value = json.loads(body)
                                    if _contains_job_array(value): captured.append((response.url, value))
                                except (ValueError, TypeError):
                                    pass
                except Exception:
                    pass
            page.on("response", on_response)
            snapshots = []
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=55000)
                try: await page.wait_for_load_state("networkidle", timeout=9000)
                except Exception: await page.wait_for_timeout(1800)
                # Dismiss consent banners only where a clear accept/continue label exists.
                for label in ("Alle akzeptieren", "Akzeptieren", "Accept all", "Accept", "Zustimmen", "Einverstanden"):
                    try:
                        locator = page.get_by_role("button", name=re.compile(re.escape(label), re.I)).first
                        if await locator.is_visible(timeout=300):
                            await locator.click(timeout=700); await page.wait_for_timeout(500); break
                    except Exception: pass
                for _ in range(40):
                    try: await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    except Exception: break
                    await page.wait_for_timeout(700)
                    clicked = False
                    for label in ("mehr laden", "weitere stellen", "mehr anzeigen", "load more", "show more", "nächste", "weiter", "next"):
                        try:
                            locator = page.get_by_text(re.compile(label, re.I)).first
                            if await locator.is_visible(timeout=250):
                                await locator.click(timeout=600); await page.wait_for_timeout(900); clicked = True; break
                        except Exception: pass
                    if not clicked:
                        try:
                            more = page.locator('button[aria-label*="next" i], button[aria-label*="weiter" i], a[rel="next"]').first
                            if await more.is_visible(timeout=200): await more.click(timeout=600); await page.wait_for_timeout(900); clicked = True
                        except Exception: pass
                    try: snapshots.append(await page.content())
                    except Exception: pass
                    if not clicked: break
                html = "\n".join(snapshots + [await page.content()])
                for fr in page.frames[1:]:
                    try: html += await fr.content()
                    except Exception: pass
                self._render_json.set(captured)
                return html, page.url
            finally:
                await ctx.close()

    async def _fetch_once(self, url):
        html, final = None, url
        self.last_fetch_error = None
        self._render_json.set([])
        use_browser = bool(self.browser)
        shared = await asyncio.to_thread(polite.cache_get, url, use_browser)
        if shared is not None:
            try: self._render_json.set(json.loads(shared["api_json"]) if shared["api_json"] else [])
            except (ValueError, TypeError): self._render_json.set([])
            return shared["content"], shared["final_url"]
        try:
            r = await self.gate.get(url, self.max_bytes)
            if r.status >= 500 or r.status in (408, 429):
                self.last_fetch_error = f"HTTP {r.status}"
            elif r.status < 400 and "html" in r.content_type:
                html, final = r.text, r.url
            elif r.status >= 400:
                self.last_fetch_error = f"HTTP {r.status}"
        except polite.RobotsDenied as exc:
            self.last_fetch_error = f"robots.txt: {exc}"
            return None, url                  # pas de contournement par le navigateur
        except netguard.BlockedURL as exc:
            self.last_fetch_error = f"Blockiert: {exc}"
            return None, url
        except Exception as exc:
            self.last_fetch_error = f"{type(exc).__name__}: {exc}"
        # Dornier's page deliberately leaves its vacancies out of the initial HTML;
        # JavaScript POSTs a form to load_career_board_items. Do this directly before
        # considering any Playwright render, and detect by saved URL OR source signature.
        is_dornier_board = bool(re.search(r"lindauerdornier\.com", urlparse(url).netloc, re.I)
                                and re.search(r"/karriere/stellenportal", urlparse(url).path, re.I))
        if html and (is_dornier_board or re.search(r"load_career_board_items", html, re.I)):
            match = re.search(r"(?:const|let)\s+formUrl\s*=\s*['\"]([^'\"]*load_career_board_items/?)['\"]", html, re.I)
            endpoint = urljoin(final, match.group(1)) if match else urljoin(final.rstrip("/") + "/", "load_career_board_items/")
            try:
                response = await self.gate.post(endpoint, self.max_bytes, data={}, headers={"Referer": final, "X-Requested-With": "XMLHttpRequest"})
                if response.status < 400 and response.text.strip():
                    self._render_json.set([])
                    await asyncio.to_thread(polite.cache_put, url, use_browser, response.url, response.text)
                    return response.text, response.url
                self.last_fetch_error = f"Dornier POST HTTP {response.status}"
            except Exception as exc:
                self.last_fetch_error = f"Dornier POST {type(exc).__name__}: {exc}"
        text_len = len(visible_text(html)) if html else 0
        needs_js = (html is None or text_len < 800 or JS_HINTS.search(html[:30000])
                    or (ATS_HOSTS.search(urlparse(final).netloc) and text_len < 3000)
                    or "<iframe" in (html or "").lower())
        if needs_js and self.browser:
            try:
                await self.gate.prepare(url)
                rendered = await self._render(url)
                self.last_fetch_error = None
                await self._cache_result(url, use_browser, rendered)
                return rendered
            except (polite.RobotsDenied, netguard.BlockedURL) as exc:
                self.last_fetch_error = f"{type(exc).__name__}: {exc}"
            except Exception as exc:
                self.last_fetch_error = f"{type(exc).__name__}: {exc}"
        elif html:
            await self._cache_result(url, use_browser, (html, final))
        return html, final

    async def _cache_result(self, url, use_browser, result):
        html, final = result
        if not html or self.last_fetch_error:
            return
        try: api = json.dumps(self._render_json.get() or [], ensure_ascii=False)
        except (TypeError, ValueError): api = None
        await asyncio.to_thread(polite.cache_put, url, use_browser, final or url, html, api if api != "[]" else None)

    async def fetch(self, url):
        """Fetch with hard per-page deadline and bounded 429/5xx retries per host."""
        host = (urlparse(url).hostname or "").lower()
        semaphore = self.domain_semaphores[host]
        for attempt in range(4):
            try:
                async with semaphore:
                    result = await asyncio.wait_for(self._fetch_once(url), timeout=38)
                error = self.last_fetch_error or ""
                transient = bool(re.search(r"HTTP (?:429|5\d\d|408)|Timeout|ConnectError|ConnectTimeout|ReadError", error, re.I))
                if not transient or attempt == 3:
                    return result
            except asyncio.TimeoutError:
                self.last_fetch_error = "Timeout: Seitenlimit 38 Sekunden"
                if attempt == 3:
                    return None, url
            delay = min(8.0, 0.75 * (2 ** attempt))
            await asyncio.sleep(delay)
        return None, url

    def _links(self, html, base, pattern):
        soup = BeautifulSoup(html, "html.parser")
        base_site = site(urlparse(base).netloc)
        out = []
        for tag in soup.find_all(["a", "iframe"]):
            href = tag.get("href") or tag.get("src")
            if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
                continue
            url = urljoin(base, href).split("#")[0]
            host = urlparse(url).netloc
            if not host or BLOCKED.search(host) or url.lower().endswith((".pdf", ".jpg", ".png", ".zip")):
                continue
            is_ats = bool(ATS_HOSTS.search(host))
            if site(host) != base_site and not is_ats:
                continue
            text = tag.get_text(" ", strip=True) if tag.name == "a" else ""
            if (tag.name == "iframe" and is_ats) or pattern.search(href) or pattern.search(text):
                out.append((url, text))
        # Links mit Projekt-/Technik-Bezug zuerst
        out.sort(key=lambda x: 0 if PRIORITY.search(x[1] + x[0]) else 1)
        return list(dict.fromkeys(u for u, _ in out))

    def _career_candidates(self, html, base):
        """Candidate career links scored by both anchor text and URL; specific listings outrank generic career pages."""
        soup = BeautifulSoup(html, "html.parser")
        base_site = site(urlparse(base).netloc)
        ranked = {}
        for tag in soup.find_all(["a", "iframe"]):
            href = tag.get("href") or tag.get("src")
            if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
                continue
            url = urljoin(base, href).split("#")[0]
            parsed = urlparse(url)
            if not parsed.netloc or BLOCKED.search(parsed.netloc) or url.lower().endswith((".pdf", ".jpg", ".png", ".zip")):
                continue
            is_ats = bool(ATS_HOSTS.search(parsed.netloc))
            if site(parsed.netloc) != base_site and not is_ats:
                continue
            anchor = tag.get_text(" ", strip=True) if tag.name == "a" else ""
            matched = bool(CAREER_WORDS.search(anchor + " " + parsed.path + " " + parsed.netloc))
            if (tag.name == "iframe" and is_ats) or matched:
                path = parsed.path.casefold()
                # Specific vacancies/listings beat landing pages such as /karriere.
                score = 0
                if re.search(r"stellenangebote|offene[-_ ]?stellen|vacanc|jobs", anchor + " " + path, re.I): score += 40
                if re.search(r"/karriere/.+|/career/.+|/jobs/.+", path, re.I): score += 15
                if is_ats: score += 12
                if re.search(r"ausbildung|bewerbung|join|work-with-us", anchor + " " + path, re.I): score += 8
                score += min(len(path.split("/")), 7)
                ranked[url] = max(score, ranked.get(url, -1))
        return [u for u, _ in sorted(ranked.items(), key=lambda pair: (-pair[1], pair[0]))]

    async def crawl_jobs(self, listing_url, max_pages=None, max_offers=None, page_timeout=None):
        cfg = get_settings()
        max_pages = min(int(max_pages or cfg.crawl_max_pages), 100)
        max_offers = min(int(max_offers or cfg.crawl_max_offers), 5000)
        page_timeout = int(page_timeout or cfg.crawl_page_timeout)
        """Collect listing rows only; page failures are recorded and never discard prior rows."""
        jobs, errors, visited, current = [], [], set(), listing_url
        seen_jobs = set()
        page_count = 0
        previous_rows = []
        for _ in range(max(1, min(int(max_pages), 100))):
            if not current or current in visited or len(jobs) >= max_offers: break
            visited.add(current); page_count += 1
            try:
                html, final = None, current
                # Retry transient stalls; preserve all previously collected pages if retries fail.
                for attempt in range(3):
                    try:
                        html, final = await asyncio.wait_for(self._fetch_once(current), timeout=page_timeout)
                        if html: break
                    except asyncio.TimeoutError:
                        self.last_fetch_error = f"Timeout: Seitenlimit {page_timeout} Sekunden"
                    if attempt < 2:
                        await asyncio.sleep(0.5 * (attempt + 1))
                if not html:
                    errors.append(f"{current}: {self.last_fetch_error or 'kein HTML'}")
                    # Stop if first page failed; otherwise keep already collected partial results.
                    break
                current = final or current
                api_data = [value for api_url, value in (self._render_json.get() or [])]
                # Liebherr SSR ships the active listing page inside Next.js hydration JSON.
                # Extract that payload directly: HTML cards alone omit some fields and the
                # page parameter is `p`, not `page`.
                for raw in re.findall(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', html or "", re.I | re.S):
                    try:
                        data = json.loads(html_lib.unescape(raw))
                        api_data.append(data)
                    except (ValueError, TypeError):
                        continue
                found = extract_listing_jobs(html, current, api_data, limit=max_offers)
                page_new_count = 0
                for row in found:
                    key = row["url"].casefold()
                    if key not in seen_jobs:
                        seen_jobs.add(key); jobs.append(row); page_new_count += 1
                        if len(jobs) >= max_offers: break
                # Stop when pagination repeats an already-seen result page, even if the
                # portal's links/offsets keep advertising further pages.
                following = _next_listing_url(html, current, found)
                previous_rows = found
                if not following or following in visited or not found or page_new_count == 0: break
                current = following
            except asyncio.TimeoutError:
                failed_url = current
                errors.append(f"{failed_url}: Timeout après {page_timeout}s")
                # A failed numbered/cursor page is skipped; previously collected pages survive.
                following = _next_listing_url("", failed_url, previous_rows) if previous_rows else None
                if not following or following in visited:
                    break
                current = following
            except Exception as exc:
                errors.append(f"{current}: {type(exc).__name__}: {exc}")
                break
        return {"jobs": jobs[:max_offers], "pages": page_count, "errors": errors,
                "truncated": len(jobs) >= max_offers}

    async def career_text(self, start_url, max_pages=4, max_details=6, max_chars=30000, career_url=None):
        self.last_career_status = "unknown"
        self.last_career_url = career_url or start_url
        root = (career_url or "").strip() or start_url
        html, final = await self.fetch(root)
        homepage_error = self.last_fetch_error
        if not html or (homepage_error and re.search(r"HTTP 5\d\d|HTTP (408|429)|Timeout|ConnectError|ConnectTimeout|ReadError", homepage_error, re.I)):
            self.last_career_status = "temporary_error"
            self.last_career_error = ("Bot-Block/HTTP-Fehler: " if re.search(r"HTTP 403|HTTP 429", homepage_error or "", re.I) else "Seite nicht abrufbar: ") + (homepage_error or "kein HTML")
            return None
        pages = self._career_candidates(html, final)[:max_pages]
        is_career_url = bool(CAREER_WORDS.search(urlparse(final).path + " " + urlparse(final).netloc))
        if is_career_url or career_url: pages.insert(0, final)
        elif not pages:
            self.last_career_status = "no_careers"; self.last_career_error = "keine Karriereseite gefunden"; return None
        texts, details, visited = [], [], set()
        for link in dict.fromkeys(pages):
            if link in visited: continue
            visited.add(link)
            h, f = await self.fetch(link)
            if not h: continue
            self.last_career_url = f
            text = visible_text(h, 18000)
            compact = extract_job_links(h, f)
            api = self._render_json.get() if f == final or link == final else []
            api_rows=[]
            if api:
                for api_url, data in api:
                    api_rows.extend(_json_job_lines(data))
                if api_rows:
                    dedup={str(x.get("url") or x.get("title")):x for x in api_rows}
                    text += "\nAPI-Stellen: " + json.dumps(list(dedup.values())[:250], ensure_ascii=False, separators=(",", ":"))[:12000]
            if compact:
                text += "\nGefundene Stellenlinks (Titel | URL): " + json.dumps(compact, ensure_ascii=False, separators=(",", ":"))[:12000]
            if text.strip() and (visible_text(h, 500).strip() or compact or api_rows): texts.append(f"=== Karriereseite: {f} ===\n{text}")
            details.extend(self._links(h, f, DETAIL_WORDS)); details.extend(self._career_candidates(h, f))
        followups = [d for d in dict.fromkeys(details) if d not in visited]
        for link in followups[:max_details]:
            h, f = await self.fetch(link)
            if h:
                self.last_career_url = f
                detail = visible_text(h, 5000)
                jobs = extract_job_links(h, f, limit=30)
                if jobs: detail += "\nStellenlinks: " + json.dumps(jobs, ensure_ascii=False, separators=(",", ":"))
                texts.append(f"=== Stellenanzeige: {f} ===\n{detail}")
        text = "\n\n".join(texts)
        if text.strip():
            self.last_career_status = "found"; self.last_career_error = ""; return text[:max_chars]
        error = homepage_error or ""
        if JS_HINTS.search(html) and not self.browser:
            reason = "JS nicht gerendert (Playwright fehlt oder Browser-Modus deaktiviert)"
        elif re.search(r"captcha|access denied|bot detection|automated queries|cloudflare", html, re.I):
            reason = "Bot-Block/Captcha erkannt"
        elif len(visible_text(html)) < 80:
            reason = "Seite leer: kaum sichtbarer Text nach Abruf"
        else:
            reason = "keine Stellenlinks und kein auswertbarer Seitentext"
        self.last_career_status = "unusable_page"; self.last_career_error = reason + (f" ({error})" if error else "")
        return None

