(()=>{
const T={de:{title:'Mein Konto',back:'← Zurück zu JobFinder',keys_title:'API-Schlüssel',imp_title:'Daten importieren',imp_hint:'Importiere deine alte Datenbank (jobfinder.db) in DIESES Konto. Erst eine Vorschau: Es wird nichts geschrieben, bis du bestätigst. API-Schlüssel werden nie importiert.',imp_file:'Datei jobfinder.db',imp_mode:'Modus',
imp_merge:'Ergänzen (empfohlen): fehlende Firmen, Stellen und Kosten hinzufügen – nichts Vorhandenes wird verändert',imp_replace:'Ersetzen: meine aktuellen Firmen, Stellen und Kosten zuerst löschen',
imp_settings:'Profil, Kriterien und Standort übernehmen (bei „Ergänzen“ nur, wenn sie noch leer sind)',imp_preview:'Vorschau anzeigen',imp_confirm:'Ich habe verstanden: Meine aktuellen Firmen, Stellen und Kosten werden gelöscht (Tipp: vorher oben als JSON exportieren).',imp_go:'Jetzt importieren',
imp_no_file:'Bitte zuerst eine Datei auswählen.',imp_previewing:'Datei wird geprüft …',imp_importing:'Import läuft …',imp_done:'Import abgeschlossen.',imp_open:'Zur Übersicht',
imp_c_what:'Daten',imp_c_file:'In der Datei',imp_c_new:'Neu',imp_c_exist:'Schon vorhanden',imp_c_bad:'Ungültig',imp_c_del:'Gelöscht',
imp_t_companies:'Firmen',imp_t_jobs:'Stellen',imp_t_company_state:'Analysestände',imp_t_run_totals:'Kostenverlauf',
imp_preview_note:'Vorschau – noch nichts wurde geändert.',imp_settings_applied:'Übernommene Einstellungen',imp_settings_none:'keine',imp_replace_note:'Beim Ersetzen werden die Zeilen unter „Gelöscht“ zuerst entfernt.',
import_invalid_file:'Das ist keine lesbare SQLite-Datenbank.',import_empty:'Die Datei ist leer oder enthält keine JobFinder-Daten.',import_too_large:'Die Datei ist zu groß.',import_too_many_rows:'Die Datei enthält zu viele Einträge.',
import_confirm_required:'Bitte das Ersetzen bestätigen.',import_busy:'Es läuft oder wartet gerade eine Aufgabe. Bitte erst beenden oder stoppen.',import_failed:'Import fehlgeschlagen – es wurde nichts verändert.',
keys_hint:'Jeder Schlüssel gehört nur dir, wird verschlüsselt gespeichert und nie wieder angezeigt (nur die letzten 4 Zeichen). Ein Modell ist nur wählbar, wenn du den Schlüssel seines Anbieters hinterlegt hast. Kosten entstehen bei deinem Anbieter.',
save:'Speichern',replace:'Ersetzen',remove:'Löschen',test:'Testen',cancel:'Abbrechen',not_set:'nicht hinterlegt',set:'hinterlegt',placeholder:'Schlüssel einfügen',
saved:'Gespeichert.',removed:'Gelöscht.',tested_ok:'Schlüssel funktioniert.',confirm_remove:'Schlüssel wirklich löschen?',testing:'Teste …',
invalid_key_format:'Ungültiges Schlüsselformat.',unknown_provider:'Unbekannter Anbieter.',invalid_key:'Der Anbieter lehnt diesen Schlüssel ab.',rate_limited_by_provider:'Der Anbieter meldet zu viele Anfragen; später erneut testen.',
provider_error:'Der Anbieter hat unerwartet geantwortet.',unreachable:'Anbieter nicht erreichbar.',no_key:'Kein Schlüssel hinterlegt.',no_model_to_test:'Kein Modell zum Testen vorhanden.',rate_limited:'Zu viele Versuche. Bitte später erneut versuchen.',
last_ok:'zuletzt getestet: OK',last_bad:'zuletzt getestet: fehlgeschlagen',
pw_title:'Passwort ändern',pw_current:'Aktuelles Passwort',pw_new:'Neues Passwort (mind. 10 Zeichen)',pw_new2:'Neues Passwort wiederholen',pw_btn:'Passwort ändern',
pw_done:'Passwort geändert. Alle anderen Sitzungen wurden beendet.',mismatch:'Die Passwörter sind nicht identisch.',wrong_password:'Das aktuelle Passwort ist falsch.',
password_too_short:'Passwort zu kurz (mind. 10 Zeichen).',password_too_long:'Passwort zu lang.',password_too_weak:'Passwort zu einfach.',password_same_as_email:'Das Passwort darf nicht der E-Mail entsprechen.',
data_title:'Meine Daten',data_hint:'Exportiert alle deine Daten (Firmen, Stellen, Einstellungen, Kosten) als JSON. API-Schlüssel werden nie exportiert.',export_btn:'Daten als JSON exportieren',
del_title:'Konto löschen',del_hint:'Löscht dein Konto und ALLE deine Daten endgültig (inkl. API-Schlüssel). Das kann nicht rückgängig gemacht werden.',del_pw:'Passwort zur Bestätigung',del_btn:'Konto endgültig löschen',
del_confirm:'Wirklich ALLES endgültig löschen?',last_admin:'Der letzte Administrator kann nicht gelöscht werden.',logout:'Abmelden',generic:'Fehler. Bitte später erneut versuchen.',invalid_input:'Eingabe ungültig.',
providers:{anthropic:'Anthropic (Claude)',openai:'OpenAI (ChatGPT)',gemini:'Google Gemini',deepseek:'DeepSeek',dashscope:'DashScope (Qwen)',openrouter:'OpenRouter',agnes:'Agnes AI',google_maps:'Google Maps (Firmensuche)'}},
en:{title:'My account',back:'← Back to JobFinder',keys_title:'API keys',imp_title:'Import data',imp_hint:'Import your old database (jobfinder.db) into THIS account. A preview comes first: nothing is written until you confirm. API keys are never imported.',imp_file:'File jobfinder.db',imp_mode:'Mode',
imp_merge:'Merge (recommended): add missing companies, jobs and costs – nothing existing is changed',imp_replace:'Replace: first delete my current companies, jobs and costs',
imp_settings:'Also take over profile, criteria and location (when merging: only if they are still empty)',imp_preview:'Show preview',imp_confirm:'I understand: my current companies, jobs and costs will be deleted (tip: export them as JSON above first).',imp_go:'Import now',
imp_no_file:'Please choose a file first.',imp_previewing:'Checking file …',imp_importing:'Importing …',imp_done:'Import finished.',imp_open:'Go to overview',
imp_c_what:'Data',imp_c_file:'In file',imp_c_new:'New',imp_c_exist:'Already present',imp_c_bad:'Invalid',imp_c_del:'Deleted',
imp_t_companies:'Companies',imp_t_jobs:'Jobs',imp_t_company_state:'Analysis states',imp_t_run_totals:'Cost history',
imp_preview_note:'Preview – nothing has been changed yet.',imp_settings_applied:'Settings taken over',imp_settings_none:'none',imp_replace_note:'When replacing, the rows under “Deleted” are removed first.',
import_invalid_file:'This is not a readable SQLite database.',import_empty:'The file is empty or contains no JobFinder data.',import_too_large:'The file is too large.',import_too_many_rows:'The file contains too many entries.',
import_confirm_required:'Please confirm the replacement.',import_busy:'A task is running or queued. Please finish or stop it first.',import_failed:'Import failed – nothing was changed.',
keys_hint:'Each key belongs only to you, is stored encrypted and is never shown again (only the last 4 characters). A model can only be selected if you saved its provider\'s key. Costs are billed by your provider.',
save:'Save',replace:'Replace',remove:'Delete',test:'Test',cancel:'Cancel',not_set:'not set',set:'saved',placeholder:'Paste key',
saved:'Saved.',removed:'Deleted.',tested_ok:'Key works.',confirm_remove:'Really delete this key?',testing:'Testing …',
invalid_key_format:'Invalid key format.',unknown_provider:'Unknown provider.',invalid_key:'The provider rejects this key.',rate_limited_by_provider:'The provider reports too many requests; test again later.',
provider_error:'The provider answered unexpectedly.',unreachable:'Provider unreachable.',no_key:'No key saved.',no_model_to_test:'No model available to test.',rate_limited:'Too many attempts. Please try again later.',
last_ok:'last test: OK',last_bad:'last test: failed',
pw_title:'Change password',pw_current:'Current password',pw_new:'New password (min. 10 characters)',pw_new2:'Repeat new password',pw_btn:'Change password',
pw_done:'Password changed. All other sessions were ended.',mismatch:'The passwords do not match.',wrong_password:'The current password is wrong.',
password_too_short:'Password too short (min. 10 characters).',password_too_long:'Password too long.',password_too_weak:'Password too weak.',password_same_as_email:'The password must not equal the email.',
data_title:'My data',data_hint:'Exports all your data (companies, jobs, settings, costs) as JSON. API keys are never exported.',export_btn:'Export data as JSON',
del_title:'Delete account',del_hint:'Permanently deletes your account and ALL your data (including API keys). This cannot be undone.',del_pw:'Password to confirm',del_btn:'Delete account permanently',
del_confirm:'Really delete EVERYTHING permanently?',last_admin:'The last administrator cannot be deleted.',logout:'Sign out',generic:'Error. Please try again later.',invalid_input:'Invalid input.',
providers:{anthropic:'Anthropic (Claude)',openai:'OpenAI (ChatGPT)',gemini:'Google Gemini',deepseek:'DeepSeek',dashscope:'DashScope (Qwen)',openrouter:'OpenRouter',agnes:'Agnes AI',google_maps:'Google Maps (company search)'}}};
let lang=localStorage.getItem('lang')||((navigator.language||'de').startsWith('en')?'en':'de'),csrf=null,me=null,keysState=[];
const $=id=>document.getElementById(id),tr=k=>(T[lang]&&T[lang][k])||T.de[k]||k;
function el(tag,attrs={},...kids){const e=document.createElement(tag);for(const[k,v]of Object.entries(attrs)){if(k==='class')e.className=v;else if(k==='text')e.textContent=v;else e.setAttribute(k,v)}kids.forEach(c=>e.append(c));return e}
function show(id,text,kind){const n=$(id);n.textContent=text;n.className=kind||''}
async function api(path,opt={}){
  const method=(opt.method||'GET').toUpperCase();const headers={'Content-Type':'application/json'};
  if(method!=='GET'){if(!csrf){const r=await fetch('/api/auth/me');if(r.status===401){location.href='/login';throw Error()}const d=await r.json();csrf=d.csrf_token;me=d}headers['X-CSRF-Token']=csrf}
  const r=await fetch(path,{...opt,method,headers,credentials:'same-origin'});let d={};try{d=await r.json()}catch{}
  if(r.status===401){location.href='/login';throw Error()}
  if(!r.ok){const e=new Error(tr(d.code)||tr('generic'));e.code=d.code;throw e}return d}
function apply(){document.documentElement.lang=lang;document.querySelectorAll('[data-i18n]').forEach(e=>e.textContent=tr(e.dataset.i18n));document.title='JobFinder – '+tr('title');renderKeys()}
document.querySelectorAll('[data-lang]').forEach(b=>b.addEventListener('click',()=>{lang=b.dataset.lang;localStorage.setItem('lang',lang);apply()}));
function renderKeys(){
  const box=$('keys');box.replaceChildren();
  keysState.forEach(k=>{
    const name=T[lang].providers[k.provider]||k.label;
    const state=k.configured?el('span',{class:'keystate'},`${tr('set')}: `,el('code',{text:k.display}),k.last_test_ok===true?' · '+tr('last_ok'):k.last_test_ok===false?' · '+tr('last_bad'):''):el('span',{class:'keystate',text:tr('not_set')});
    const actions=el('span');
    const input=el('input',{type:'password',autocomplete:'off',spellcheck:'false',placeholder:tr('placeholder'),'aria-label':name});
    const fields=el('div',{class:'fields'},input);fields.hidden=!!k.configured;
    const save=el('button',{type:'button',class:'small',text:tr('save')});fields.append(save);
    save.addEventListener('click',async()=>{try{const d=await api('/api/account/keys/'+k.provider,{method:'PUT',body:JSON.stringify({key:input.value})});input.value='';keysState=d.keys;show('keysMsg',tr('saved'),'okmsg');renderKeys()}catch(e){show('keysMsg',e.message,'err')}});
    if(k.configured){
      const rep=el('button',{type:'button',class:'small',text:tr('replace')});rep.addEventListener('click',()=>{fields.hidden=!fields.hidden;if(!fields.hidden)input.focus()});
      const test=el('button',{type:'button',class:'small',text:tr('test')});test.addEventListener('click',async()=>{show('keysMsg',tr('testing'),'');try{const d=await api('/api/account/keys/'+k.provider+'/test',{method:'POST'});show('keysMsg',name+': '+(d.ok?tr('tested_ok'):tr(d.code)),d.ok?'okmsg':'err');keysState=(await api('/api/account/keys')).keys;renderKeys()}catch(e){show('keysMsg',e.message,'err')}});
      const del=el('button',{type:'button',class:'small',text:tr('remove')});del.addEventListener('click',async()=>{if(!confirm(tr('confirm_remove')))return;try{const d=await api('/api/account/keys/'+k.provider,{method:'DELETE'});keysState=d.keys;show('keysMsg',tr('removed'),'okmsg');renderKeys()}catch(e){show('keysMsg',e.message,'err')}});
      actions.append(rep,' ',test,' ',del)}
    box.append(el('div',{class:'keyrow'},el('div',{},el('div',{class:'keyname',text:name}),state),actions,fields))})}
$('pwForm').addEventListener('submit',async e=>{e.preventDefault();show('pwMsg','','');
  if($('pwNew').value!==$('pwNew2').value)return show('pwMsg',tr('mismatch'),'err');
  try{const d=await api('/api/auth/change-password',{method:'POST',body:JSON.stringify({current_password:$('pwCurrent').value,new_password:$('pwNew').value})});csrf=d.csrf_token;$('pwForm').reset();show('pwMsg',tr('pw_done'),'okmsg')}catch(err){show('pwMsg',err.message,'err')}});
$('delForm').addEventListener('submit',async e=>{e.preventDefault();show('delMsg','','');if(!confirm(tr('del_confirm')))return;
  try{await api('/api/auth/delete-account',{method:'POST',body:JSON.stringify({password:$('delPw').value})});location.href='/login'}catch(err){show('delMsg',err.message,'err')}});
$('logout').addEventListener('click',async()=>{try{await api('/api/auth/logout',{method:'POST'})}finally{location.href='/login'}});

/* Import d'une ancienne base : 1) essai à blanc (rien n'est écrit)  2) import réel après confirmation */
let impSig='';
const impMode=()=>document.querySelector('input[name=impMode]:checked').value;
function impReset(){$('impResult').hidden=true;$('impGo').hidden=true;$('impReplaceBox').hidden=true;$('impConfirm').checked=false;impSig='';show('impMsg','','')}
async function impUpload(dry){
  const f=$('impFile').files[0];if(!f)throw new Error(tr('imp_no_file'));
  const q=new URLSearchParams({mode:impMode(),dry_run:String(dry),with_settings:String($('impSettings').checked),confirm_replace:String($('impConfirm').checked)});
  const r=await fetch('/api/account/import?'+q,{method:'POST',body:f,credentials:'same-origin',headers:{'X-CSRF-Token':csrf,'Content-Type':'application/octet-stream'}});
  let d={};try{d=await r.json()}catch{}
  if(r.status===401){location.href='/login';throw Error()}
  if(!r.ok){const e=new Error(tr(d.code)||tr('generic'));e.code=d.code;throw e}return d}
function impRender(d){
  const box=$('impResult'),replace=d.mode==='replace';box.replaceChildren();
  const head=['imp_c_what','imp_c_file','imp_c_new','imp_c_exist','imp_c_bad'].concat(replace?['imp_c_del']:[]);
  const t=el('table'),hr=el('tr');head.forEach(k=>hr.append(el('th',{text:tr(k)})));t.append(el('thead',{},hr));const b=el('tbody');
  for(const name of ['companies','jobs','company_state','run_totals']){const r=d.tables[name];
    const tr_=el('tr',{},el('td',{text:tr('imp_t_'+name)}),el('td',{text:String(r.in_file)}),el('td',{text:String(r.added)}),el('td',{text:String(r.existing)}),el('td',{text:String(r.invalid)}));
    if(replace)tr_.append(el('td',{text:String(d.deleted[name]??0)}));b.append(tr_)}
  t.append(b);box.append(t);
  box.append(el('p',{class:'note',text:`${tr('imp_settings_applied')}: ${d.settings_applied.length?d.settings_applied.join(', '):tr('imp_settings_none')}`}));
  if(replace)box.append(el('p',{class:'note',text:tr('imp_replace_note')}));
  box.hidden=false}
function impSync(){const need=impMode()==='replace';$('impGo').className=need?'dangerbtn':'primary';$('impReplaceBox').hidden=$('impResult').hidden||!need;$('impGo').hidden=$('impResult').hidden;$('impGo').disabled=need&&!$('impConfirm').checked}
['impFile','impSettings'].forEach(id=>$(id).addEventListener('change',impReset));
document.querySelectorAll('input[name=impMode]').forEach(r=>r.addEventListener('change',impReset));
$('impConfirm').addEventListener('change',impSync);
$('impPreview').addEventListener('click',async()=>{impReset();show('impMsg',tr('imp_previewing'),'');$('impPreview').disabled=true;
  try{const d=await impUpload(true);impRender(d);impSig=impMode();show('impMsg',tr('imp_preview_note'),'okmsg');impSync()}catch(e){show('impMsg',e.message,'err')}finally{$('impPreview').disabled=false}});
$('impGo').addEventListener('click',async()=>{if(impSig!==impMode())return impReset();show('impMsg',tr('imp_importing'),'');$('impGo').disabled=true;$('impPreview').disabled=true;
  try{const d=await impUpload(false);impRender(d);$('impGo').hidden=true;$('impReplaceBox').hidden=true;
    const msg=$('impMsg');msg.className='okmsg';msg.replaceChildren(document.createTextNode(tr('imp_done')+' '),el('a',{href:'/',text:tr('imp_open')}))}
  catch(e){show('impMsg',e.message,'err');$('impGo').disabled=false}finally{$('impPreview').disabled=false}});
(async()=>{try{const r=await fetch('/api/auth/me');if(r.status===401){location.href='/login';return}me=await r.json();csrf=me.csrf_token;$('who').textContent=me.email;keysState=(await api('/api/account/keys')).keys}catch{}apply()})();
})();
