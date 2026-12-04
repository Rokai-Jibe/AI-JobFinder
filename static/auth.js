(()=>{
const T={de:{
title_login:'Anmelden',title_register:'Konto erstellen',title_forgot:'Passwort vergessen',title_reset:'Neues Passwort',title_confirm:'E-Mail bestätigen',
btn_login:'Anmelden',btn_register:'Registrieren',btn_forgot:'Link senden',btn_reset:'Passwort speichern',btn_confirm:'E-Mail-Adresse bestätigen',
lbl_email:'E-Mail',lbl_password:'Passwort',lbl_password_new:'Passwort (mind. 10 Zeichen)',lbl_password2:'Passwort wiederholen',lbl_invite:'Einladungscode',
lnk_forgot:'Passwort vergessen?',no_email:'Auf diesem Server ist der E-Mail-Versand aus. Bitte den Administrator um ein neues Passwort.',lnk_legal:'Impressum',lnk_privacy:'Datenschutz',lnk_register:'Konto erstellen',lnk_login:'Zur Anmeldung',
hint_password:'Mindestens 10 Zeichen. Ein langer Satz ist ein gutes Passwort.',confirm_text:'Klicke auf den Button, um deine E-Mail-Adresse zu bestätigen.',
ok_register:'Fast geschafft: Wir haben (falls möglich) eine E-Mail zur Bestätigung gesendet.',ok_forgot:'Falls ein Konto existiert, wurde eine E-Mail gesendet.',
ok_reset:'Passwort geändert. Du kannst dich jetzt anmelden.',ok_confirm:'E-Mail bestätigt. Du kannst dich jetzt anmelden.',
mismatch:'Die Passwörter sind nicht identisch.',no_token:'Link ungültig: Bitte den Link aus der E-Mail erneut öffnen.',
invalid_credentials:'Anmeldung fehlgeschlagen (falsche Daten oder Konto vorübergehend gesperrt).',email_not_confirmed:'Bitte bestätige zuerst deine E-Mail-Adresse.',
rate_limited:'Zu viele Versuche. Bitte später erneut versuchen.',signup_closed:'Die Registrierung ist geschlossen.',invite_required:'Ein Einladungscode ist erforderlich.',
invite_invalid:'Einladungscode ungültig, abgelaufen oder bereits verwendet.',invalid_token:'Link ungültig, abgelaufen oder bereits verwendet.',
password_too_short:'Passwort zu kurz (mind. 10 Zeichen).',password_too_long:'Passwort zu lang.',password_too_weak:'Passwort zu einfach.',password_same_as_email:'Das Passwort darf nicht der E-Mail entsprechen.',
invalid_input:'Eingabe ungültig. Bitte prüfen.',bad_origin:'Anfrage abgelehnt.',payload_too_large:'Anfrage zu groß.',generic:'Fehler. Bitte später erneut versuchen.'},
en:{
title_login:'Sign in',title_register:'Create account',title_forgot:'Forgot password',title_reset:'New password',title_confirm:'Confirm email',
btn_login:'Sign in',btn_register:'Sign up',btn_forgot:'Send link',btn_reset:'Save password',btn_confirm:'Confirm email address',
lbl_email:'Email',lbl_password:'Password',lbl_password_new:'Password (min. 10 characters)',lbl_password2:'Repeat password',lbl_invite:'Invitation code',
lnk_forgot:'Forgot password?',no_email:'Email is turned off on this server. Please ask the administrator for a new password.',lnk_legal:'Legal notice',lnk_privacy:'Privacy',lnk_register:'Create account',lnk_login:'Back to sign in',
hint_password:'At least 10 characters. A long sentence makes a good password.',confirm_text:'Click the button to confirm your email address.',
ok_register:'Almost done: we sent (if possible) a confirmation email.',ok_forgot:'If an account exists, an email was sent.',
ok_reset:'Password changed. You can sign in now.',ok_confirm:'Email confirmed. You can sign in now.',
mismatch:'The passwords do not match.',no_token:'Invalid link: please open the link from the email again.',
invalid_credentials:'Sign-in failed (wrong details or account temporarily locked).',email_not_confirmed:'Please confirm your email address first.',
rate_limited:'Too many attempts. Please try again later.',signup_closed:'Registration is closed.',invite_required:'An invitation code is required.',
invite_invalid:'Invitation code invalid, expired or already used.',invalid_token:'Link invalid, expired or already used.',
password_too_short:'Password too short (min. 10 characters).',password_too_long:'Password too long.',password_too_weak:'Password too weak.',password_same_as_email:'The password must not equal the email.',
invalid_input:'Invalid input. Please check.',bad_origin:'Request refused.',payload_too_large:'Request too large.',generic:'Error. Please try again later.'}};
let lang=localStorage.getItem('lang')||((navigator.language||'de').startsWith('en')?'en':'de');
const $=id=>document.getElementById(id),page=document.body.dataset.page,msg=$('msg');
const tr=k=>(T[lang]&&T[lang][k])||T.de[k]||k;
function apply(){document.documentElement.lang=lang;document.querySelectorAll('[data-i18n]').forEach(e=>e.textContent=tr(e.dataset.i18n));document.title='JobFinder – '+tr('title_'+page)}
document.querySelectorAll('[data-lang]').forEach(b=>b.addEventListener('click',()=>{lang=b.dataset.lang;localStorage.setItem('lang',lang);apply()}));
function show(text,kind){msg.textContent=text;msg.className=kind}
async function post(path,body){
  const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),credentials:'same-origin'});
  let d={};try{d=await r.json()}catch{}
  if(!r.ok){const e=new Error(tr(d.code)||tr('generic'));e.code=d.code;throw e}
  return d}
const token=()=>new URLSearchParams(location.hash.slice(1)).get('token');
const savedToken=token();
apply();
if(page==='login'||page==='forgot'){fetch('/api/auth/config').then(r=>r.json()).then(c=>{if(c.email_enabled===false){document.querySelectorAll('a[href="/forgot"]').forEach(a=>a.hidden=true);if(page==='forgot')show(tr('no_email'),'error')}}).catch(()=>{})}
if(page==='register'){fetch('/api/auth/config').then(r=>r.json()).then(c=>{if(c.signup_mode==='invite')$('inviteBox').hidden=false;if(c.signup_mode==='closed')show(tr('signup_closed'),'error')}).catch(()=>{})}
if(page==='reset'||page==='confirm'){if(!savedToken){show(tr('no_token'),'error');$('submit').disabled=true}else if(location.hash)history.replaceState(null,'',location.pathname)}
$('form').addEventListener('submit',async e=>{
  e.preventDefault();show('','');const btn=$('submit');btn.disabled=true;
  try{
    if(page==='login'){await post('/api/auth/login',{email:$('email').value,password:$('password').value});location.href='/'}
    else if(page==='register'){if($('password').value!==$('password2').value)throw Error(tr('mismatch'));
      await post('/api/auth/register',{email:$('email').value,password:$('password').value,invite_code:$('invite').value||null,language:lang});show(tr('ok_register'),'ok')}
    else if(page==='forgot'){await post('/api/auth/forgot',{email:$('email').value});show(tr('ok_forgot'),'ok')}
    else if(page==='reset'){if($('password').value!==$('password2').value)throw Error(tr('mismatch'));
      await post('/api/auth/reset',{token:savedToken,new_password:$('password').value});show(tr('ok_reset'),'ok')}
    else if(page==='confirm'){await post('/api/auth/confirm',{token:savedToken});show(tr('ok_confirm'),'ok')}
  }catch(err){show(err.message,'error');btn.disabled=false}
  if(page==='register'||page==='forgot'){btn.disabled=false}
});

})();
