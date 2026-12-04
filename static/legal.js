(()=>{let lang=localStorage.getItem('lang')||localStorage.getItem('jobfinder-language')||((navigator.language||'de').startsWith('en')?'en':'de');
function apply(){document.documentElement.lang=lang;document.querySelectorAll('[data-doc-lang]').forEach(e=>e.hidden=e.dataset.docLang!==lang)}
document.querySelectorAll('[data-lang]').forEach(b=>b.addEventListener('click',()=>{lang=b.dataset.lang;localStorage.setItem('lang',lang);apply()}));apply()})();
