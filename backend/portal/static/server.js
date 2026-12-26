/* Server mode. The Django backend adds this file to index.html; without it the page stays a standalone sample.
   It replaces the in-memory data with what the server allows this visitor to see, and sends every change to
   the server. Nothing here is a security control: the server checks each request itself. */
(() => {
const BROKEN = 'Something went wrong. Try again.';
let busy = false;
let adminCode = null;  // set while an admin still has to enter a code from their phone

// the "__Host-" cookie first: a browser may still hold the plain one from before the site used that name
const cookie = name => document.cookie.split('; ').find(c => c.startsWith(name+'='))?.slice(name.length+1);
const csrf = () => cookie('__Host-addoha_csrf') || cookie('addoha_csrf') || '';
async function api(path, body) {
  const form = body instanceof FormData;  // used to send a file; the browser sets its content type
  const options = body === undefined ? {credentials:'same-origin'} : {method:'POST', credentials:'same-origin',
    headers:{...(form ? {} : {'Content-Type':'application/json'}), 'X-CSRFToken':csrf()}, body:form ? body : JSON.stringify(body)};
  let response, data;
  try { response = await fetch('/api/'+path, options); data = await response.json(); }
  catch(e) { throw Object.assign(new Error(BROKEN), {status:response?.status}); }
  if(!response.ok) throw Object.assign(new Error(data.error || BROKEN), {status:response.status});
  return data;
}

const replace = (list, items) => list.splice(0, list.length, ...items);
function load(s) {
  for(const key in INST) delete INST[key];
  Object.assign(INST, s.inst);
  s.kids.forEach(k => { k.fam ??= {}; k.docs?.forEach(d => { d.id = String(d.id); d.url = '/api/document/'+d.id; }); });
  replace(KIDS, s.kids);
  replace(DONATIONS, s.donations);
  replace(DONORS, s.donors);
  replace(QUEUE, s.queue);
  replace(LEDGER, KIDS.flatMap(k => (k.pay || []).map(p => ({date:p[0], head:p[1], amt:p[2], rcpt:p[3], cancelled:p[4], reason:p[5], kid:k})))
    .sort((a,b) => b.date.localeCompare(a.date) || b.rcpt.localeCompare(a.rcpt, undefined, {numeric:true})));
  TODAY = s.today;  // before recalc, which counts months from it
  recalc();
  RECEIVED = s.received;
  SPENT = s.spent;
  PAGES.admin[1] = `Pending work as of ${day(TODAY)}.`;
  if(s.bkash) PAY.bKash.rows[0][1] = s.bkash;
  user = s.user;
  mustChange = s.mustChange;
  adminCode = s.adminCode;
  if(!DONORS.some(d => d.id === viewing)) viewing = DONORS[0]?.id;
}
const refresh = async () => load(await api('state'));

const say = (text, id='msg') => { const el = document.getElementById(id); if(el) el.textContent = text; };
// one request at a time, so a double click cannot act twice
async function run(work, id='msg') {
  if(busy) return;
  busy = true;
  try { await work(); }
  catch(e) {
    if(e.status === 403) { await refresh().catch(()=>{}); render(true); }
    say(e.message, id);
  }
  finally { busy = false; }
}

/* ---------- accounts ---------- */
const adminCodeView = () => `<section class="panel auth"><div class="label">Admin access</div>
    <h1 style="margin:4px 0;font-size:24px">${adminCode.key ? 'Set up your phone' : 'Enter your code'}</h1>
    ${adminCode.key ? `<div class="note">Install an authenticator app, such as Google Authenticator, on your phone. In the app, add an account and scan this picture.</div>
    <img src="${adminCode.qr}" alt="QR code for the authenticator app" width="220" height="220" style="display:block;margin:12px auto">
    <div class="note">Cannot scan it? Type this key into the app:</div>
    <div class="code" data-noi18n style="font-size:15px;letter-spacing:0;overflow-wrap:anywhere">${adminCode.key}</div>` : ''}
    <form id="codeform" class="stack" novalidate>
      <label>6-digit code from the app<input type="text" id="a-code" inputmode="numeric" autocomplete="one-time-code" maxlength="7"></label>
      <button class="btn primary">Continue</button><div id="msg" role="alert"></div></form>
    <div class="note">${adminCode.key ? 'Do not share this picture or key with anyone.' : 'Lost your phone? The person who runs the server can reset this step.'}</div></section>`;
document.addEventListener('submit', e => {
  if(e.target.id === 'codeform') run(async () => {
    await api('admin-code', {code:val('a-code')});
    await refresh();
    enter();
  });
});

signInView = () => adminCode ? adminCodeView() : `<section class="panel auth"><div class="label">Donor and admin access</div><h1 style="margin:4px 0;font-size:24px">Sign in</h1>
    <div class="note">First time? Enter the code the foundation gave you in place of a password.</div>
    <form id="loginform" class="stack" novalidate>
      <label>Mobile number or email<input type="text" id="l-id" autocomplete="username" autocapitalize="none"></label>
      <label>Password or sign-in code<input type="password" id="l-pw" autocomplete="current-password"></label>
      <button class="btn primary">Sign in</button><div id="msg" role="alert"></div></form>
    <div class="note">New donor? <a href="#signup"><b>Create an account</b></a></div>
    <div class="note">Forgot your password? Ask the foundation for a new code.</div>
    <div class="sample"><b>Demo site</b> · use made-up details only. Do not use a real password.</div></section>`;

const sampleSignUpView = signUpView;
signUpView = () => sampleSignUpView().replace(/<div class="sample">.*?<\/div>/,
  '<div class="sample"><b>Demo site</b> · use made-up details only. Do not use a real password.</div>');

signIn = () => run(async () => {
  await api('login', {login:val('l-id'), secret:val('l-pw')});
  await refresh();
  if(adminCode) { render(); return document.getElementById('a-code').focus(); }
  mustChange ? go('set-password') : enter();
});
signUp = () => run(async () => {
  await api('signup', {name:val('u-name'), login:val('u-login'), password:val('u-new'), again:val('u-again')});
  await refresh();
  go('my');
});
setFirstPassword = () => run(async () => {
  await api('set-password', {password:val('s-new'), again:val('s-again')});
  await refresh();
  go('my');
});
changePassword = () => run(async () => {
  await api('change-password', {old:val('c-old'), password:val('c-new'), again:val('c-again')});
  document.getElementById('changeform').reset();
  say('Password changed.', 'pwmsg');
}, 'pwmsg');
signOut = () => run(async () => {
  await api('logout', {});
  portal = 'public';
  await refresh();
  go('overview');
});
openSample = () => {};

addDonor = () => run(async () => {
  const made = await api('admin/donor', {name:val('d-name'), login:val('d-login')});
  await refresh();
  flash = codeNotice(donorById(made.id), made.code);
  render(true);
});

/* ---------- donations and admin actions ---------- */
giveDonation = () => run(async () => {
  const [type, via] = [...document.querySelectorAll('.pick .on')].map(x => x.dataset.v);
  const sent = readSent(via);
  if(sent.error) return say(sent.error);
  const made = await api('donate', {kid:val('who') || null, type, via, ...sent});
  clearSent();
  await refresh();
  say(`Demo only: no payment is taken. ${made.no} now waits for verification.`);
});

const kidForm = () => ({
  name:val('n-name'), cls:val('n-cls'), sex:val('n-sex'), dob:val('n-dob'), monthly:val('n-monthly'), inst:val('n-inst'),
  instDistrict:val('n-instdist'),
  family:Object.fromEntries(FAMILY.map(([key]) => [key, val('n-'+key)]))});

const sampleAct = act;
act = (name, id) => {
  if(name === 'receipt') return sampleAct(name, id);
  const at = name.startsWith('photo') ? 'ph-msg' : name.startsWith('doc') ? 'doc-msg' : name === 'record' ? 'rec-msg' : 'msg';
  run(async () => {
    if(name === 'prefs') {
      await api('prefs', {prefs:[...document.querySelectorAll('.pref input')].map(c => c.checked)});
      await refresh();
      return say('Saved.');
    }
    let done;
    if(name === 'photo') {
      if(!document.getElementById('ph-consent').checked) return say('Confirm the guardian has agreed.', at);
      done = await api('admin/photo', {kid:id, consent:true, image:await readPhoto(document.getElementById('ph-file').files[0])});
    }
    if(name === 'photodel') done = await api('admin/photo', {kid:id, remove:true});
    if(name === 'doc') {
      const form = new FormData();
      form.append('kid', id);
      form.append('kind', val('doc-kind'));
      form.append('file', await readDocument(document.getElementById('doc-file').files[0]));
      done = await api('admin/document', form);
    }
    if(name === 'docdel') {
      if(!confirmRemoval()) return;
      done = await api('admin/document-remove', {id});
    }
    if(name === 'newcode') {
      const made = await api('admin/newcode', {id});
      await refresh();
      flash = codeNotice(donorById(made.id), made.code);
      return render(true);
    }
    if(name === 'verify') done = await api('admin/verify', {no:id, amount:document.getElementById('amt-'+id)?.value ?? null});
    if(name === 'cancel') {
      done = await api('admin/cancel', {no:id, reason:val('c-reason')});
      await refresh();
      flash = done.msg;
      flashAt = 'msg';
      return go(id.startsWith('DN') ? 'admin/donations' : 'admin/payments');
    }
    if(name === 'record') {
      const gift = readGift();
      if(gift.error) return say(gift.error, at);
      say('', at);
      if(!confirmGift(gift)) return;
      done = await api('admin/donation', gift);
    }
    if(name === 'editdonor') done = await api('admin/donor-edit', {id, name:val('e-name'), login:val('e-login')});
    if(name === 'reject') done = await api('admin/reject', {no:id});
    if(name === 'approve' || name === 'discard') done = await api('admin/'+name, {id:QUEUE[+id].id});
    if(name === 'pay') done = await api('admin/pay', {kid:val('p-kid'), head:val('p-head'), amount:val('p-amt'), date:val('p-date')});
    if(name === 'addkid') done = await api('admin/yatim', {...kidForm(),
      eligible:document.getElementById('n-eligible').checked, consent:document.getElementById('n-consent').checked});
    if(name === 'editkid') done = await api('admin/yatim-edit', {...kidForm(), kid:id, dream:val('n-dream')});
    if(!done) return;
    await refresh();
    if(name === 'pay') ledgerPage.admin = 1;
    flash = done.msg;
    flashAt = at;
    // adding a photo or document keeps whatever is typed but unsaved in the details form
    at === 'msg' || at === 'rec-msg' ? render(true) : redraw();
  }, at);
};

/* ---------- Bengali for the messages that only exist in server mode ---------- */
Object.assign(BN, {
  'Support for this child has ended.':'এই শিশুর সহায়তা শেষ হয়েছে।',
  'Loading…':'লোড হচ্ছে…', 'Demo site':'প্রদর্শনী সাইট',
  '· use made-up details only. Do not use a real password.':'· শুধু বানানো তথ্য ব্যবহার করুন। আসল পাসওয়ার্ড দেবেন না।',
  'Admin access':'অ্যাডমিন প্রবেশ', 'Set up your phone':'আপনার ফোন যুক্ত করুন', 'Enter your code':'আপনার কোড লিখুন',
  'Install an authenticator app, such as Google Authenticator, on your phone. In the app, add an account and scan this picture.':'ফোনে একটি অথেনটিকেটর অ্যাপ ইনস্টল করুন, যেমন Google Authenticator। অ্যাপে নতুন অ্যাকাউন্ট যোগ করে এই ছবিটি স্ক্যান করুন।',
  'QR code for the authenticator app':'অথেনটিকেটর অ্যাপের কিউআর কোড',
  'Cannot scan it? Type this key into the app:':'স্ক্যান করতে পারছেন না? অ্যাপে এই কী লিখুন:',
  '6-digit code from the app':'অ্যাপের ৬ সংখ্যার কোড', 'Continue':'এগিয়ে যান',
  'Do not share this picture or key with anyone.':'এই ছবি বা কী কাউকে দেবেন না।',
  'Lost your phone? The person who runs the server can reset this step.':'ফোন হারিয়েছেন? যিনি সার্ভার চালান তিনি এই ধাপটি নতুন করে চালু করতে পারবেন।',
  'That code is not correct. Enter the newest one.':'কোডটি সঠিক নয়। সর্বশেষ কোডটি লিখুন।',
  'Sign in again.':'আবার সাইন ইন করুন।',
  'Saved.':'সংরক্ষিত হয়েছে।',
  'Too many attempts. Try again later.':'অনেকবার চেষ্টা হয়েছে। পরে আবার চেষ্টা করুন।',
  'Something went wrong. Try again.':'কিছু একটা সমস্যা হয়েছে। আবার চেষ্টা করুন।',
  'That password is too common. Choose another.':'এই পাসওয়ার্ডটি খুব প্রচলিত। অন্যটি বেছে নিন।',
  'Could not reach the server. Reload the page.':'সার্ভারে পৌঁছানো যাচ্ছে না। পাতাটি আবার লোড করুন।'
});
RULES.push([/^Demo only: no payment is taken\. (\S+) now waits for verification\.$/,
  m => `প্রদর্শনী মাত্র: কোনো অর্থ নেওয়া হয় না। ${m[1]} যাচাইয়ের অপেক্ষায়।`]);

/* ---------- start ---------- */
const app = document.getElementById('app');
// drop the built-in sample data at once, so only server data is ever acted on
replace(KIDS, []); replace(DONATIONS, []); replace(DONORS, []); replace(QUEUE, []); replace(LEDGER, []);
app.innerHTML = '<div class="panel">Loading…</div>';
refresh().then(() => render(), () => { app.innerHTML = '<div class="panel">Could not reach the server. Reload the page.</div>'; });
})();
