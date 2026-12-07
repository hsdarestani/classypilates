(()=>{
  const $=(s,c=document)=>c.querySelector(s), $$=(s,c=document)=>[...c.querySelectorAll(s)];
  const state={token:localStorage.getItem('cpStaffToken')||'',user:null,view:'dashboard',roles:[],permissions:[]};
  const titles={dashboard:['OPERATIONS','Overview'],bookings:['CUSTOMERS','Bookings'],customers:['CRM','Customers'],classes:['SCHEDULE','Classes & schedule'],coaches:['TEAM','Coaches'],finance:['REVENUE','Finance'],shoporders:['REVENUE','Shop Orders'],mindbodyusage:['OPERATIONS','Mindbody API Monitoring'],roles:['ACCESS CONTROL','Roles & access'],uploads:['IMPORT','Upload schedule'],procenter:['PREMIUM MODULES','Pro Center'],profile:['COACH PROFILE','My profile']};
  const studios=[['bhf1','Bahnhofsviertel · 1st Floor'],['ladies','Bahnhofsviertel · Ladies · 2nd Floor'],['sachsen','Sachsenhausen'],['bornheim','Bornheim'],['mid','Mid'],['oval','Oval']];
  const studioOptions=studios.map(x=>`<option value="${x[0]}">${x[1]}</option>`).join('');
  const toast=t=>{const el=$('#toast');el.textContent=t;el.classList.add('show');setTimeout(()=>el.classList.remove('show'),2600)};
  const esc=v=>String(v??'').replace(/[&<>'"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));
  const initials=v=>String(v||'CP').trim().split(/\s+/).map(x=>x[0]||'').join('').slice(0,2).toUpperCase();
  const coachAvatar=(coach,large=false)=>`<span class="coach-photo ${large?'large':''}"><span>${esc(initials(coach.display_name))}</span>${coach.photo_url?`<img src="${esc(coach.photo_url)}" alt="${esc(coach.display_name)}">`:''}</span>`;
  const coachLanguages=coach=>{const values=Array.isArray(coach?.languages)?coach.languages:[];const clean=values.map(value=>String(value||'').toLowerCase()).filter(value=>value==='de'||value==='en');return clean.length?[...new Set(clean)]:['de']};
  const coachLanguageBadges=coach=>coachLanguages(coach).map(code=>`<span class="coach-language-badge">${code.toUpperCase()}</span>`).join('');
  const coachLanguagePicker=(name,coach={languages:['de']})=>{const selected=coachLanguages(coach);return `<div class="coach-language-field"><span>COACH LANGUAGES</span><div class="coach-language-options"><label><input type="checkbox" name="${esc(name)}" value="de" ${selected.includes('de')?'checked':''}><b>DE</b><small>Deutsch</small></label><label><input type="checkbox" name="${esc(name)}" value="en" ${selected.includes('en')?'checked':''}><b>EN</b><small>English</small></label></div><small>Select at least one language.</small></div>`};
  const selectedCoachLanguages=(name,root=document)=>{const values=$$(`input[name="${name}"]:checked`,root).map(input=>input.value);return values.length?values:['de']};
  const locale=()=>document.documentElement.lang==='de'?'de-DE':'en-GB';
  const money=c=>new Intl.NumberFormat(locale(),{style:'currency',currency:'EUR'}).format((Number(c)||0)/100);
  const dt=v=>{try{return new Intl.DateTimeFormat(locale(),{dateStyle:'medium',timeStyle:'short'}).format(new Date(v))}catch(_){return v}};
  const has=p=>state.user?.permissions?.includes('*')||state.user?.permissions?.includes(p);
  async function api(path,opt={}){const headers={...(opt.headers||{})};if(!(opt.body instanceof FormData))headers['content-type']='application/json';if(state.token)headers.authorization=`Bearer ${state.token}`;let r;try{r=await fetch(path,{...opt,headers,credentials:'same-origin',cache:'no-store'})}catch(_){throw new Error('server_unreachable')}let data={};try{data=await r.json()}catch(_){}if(r.status===401&&path!=='/api/auth/login'){state.token='';state.user=null;localStorage.removeItem('cpStaffToken');throw new Error('login_required')}if(!r.ok)throw Object.assign(new Error(data.detail||data.error||'request_failed'),{response:r,data});return data}

  async function init(){
    let configured=true;try{const status=await api('/api/auth/status');configured=status.configured;$('#setupBox').hidden=configured;$('#loginBox').hidden=!configured}catch(_){location.replace('/login');return}
    if(!configured){$('#authScreen').hidden=false;return}
    if(state.token){try{state.user=await api('/api/auth/me')}catch(_){localStorage.removeItem('cpStaffToken');state.token=''}}
    if(!state.user){try{state.user=await api('/api/auth/me')}catch(_){location.replace(`/login?next=${encodeURIComponent(location.pathname.startsWith('/coach')?'/coach':'/admin')}`);return}}
    if(state.user.portal==='/account'){location.replace('/account');return}
    if(location.pathname==='/staff'||(state.user.portal==='/coach'&&!location.pathname.startsWith('/coach'))){location.replace(state.user.portal);return}
    showApp();
  }
  async function logout(){state.token='';state.user=null;localStorage.removeItem('cpStaffToken');localStorage.removeItem('cpAuthToken');try{await fetch('/api/auth/logout',{method:'POST',credentials:'same-origin'})}catch(_){}location.href='/login'}
  document.addEventListener('change',event=>{
    const toggle=event.target.closest?.('[data-password-toggle]');
    if(!toggle)return;
    const type=toggle.checked?'text':'password';
    String(toggle.dataset.passwordToggle||'').split(',').map(value=>value.trim()).filter(Boolean).forEach(selector=>{
      const field=$(selector);
      if(field)field.setAttribute('type',type);
    });
  });
  $('#loginBox').onsubmit=async e=>{e.preventDefault();const button=$('#loginBtn');try{button.disabled=true;button.textContent='Checking…';$('#loginMsg').textContent='';const d=await api('/api/auth/login',{method:'POST',body:JSON.stringify({email:$('#loginEmail').value.trim(),password:$('#loginPassword').value})});state.token=d.token;state.user=d.user;localStorage.setItem('cpStaffToken',d.token);history.replaceState({},'',location.pathname.startsWith('/coach')?'/coach':'/admin');showApp()}catch(e){const messages={invalid_credentials:'Email or password is incorrect.',inactive_user:'This account has been disabled.',server_unreachable:'The login server is unavailable. Please try again.',request_failed:'Login failed. Please try again.'};$('#loginMsg').textContent=messages[e.message]||e.message}finally{button.disabled=false;button.textContent='Sign in'}};
  $('#setupBtn').onclick=async()=>{try{$('#setupMsg').textContent='';const d=await api('/api/auth/bootstrap',{method:'POST',body:JSON.stringify({email:$('#setupEmail').value,password:$('#setupPassword').value,first_name:$('#setupFirst').value})});state.token=d.token;state.user=d.user;localStorage.setItem('cpStaffToken',d.token);showApp();toast('Administrator created')}catch(e){$('#setupMsg').textContent=e.message==='password_too_short'?'Password must be at least 10 characters.':e.message}};
  $('#logout').onclick=logout;$('#mobileNav').onclick=()=>$('.sidebar').classList.toggle('open');
  document.addEventListener('click',event=>{
    const trigger=event.target.closest?.('[data-customer-profile]');if(!trigger)return;
    event.preventDefault();
    customerProfileModal({email:trigger.dataset.email||'',mindbodyClientId:trigger.dataset.mb||'',localId:trigger.dataset.localId||'',name:trigger.dataset.name||'Customer'})
  });

  function showApp(){
    $('#authScreen').hidden=true;$('#authScreen').style.display='none';$('#app').hidden=false;$('#app').style.display='grid';
    const isCoach=state.user.portal==='/coach';
    document.body.classList.toggle('coach-portal',isCoach);
    document.body.classList.toggle('admin-portal',!isCoach);
    const n=[state.user.first_name,state.user.last_name].filter(Boolean).join(' ')||state.user.email;
    $('#sideName').textContent=n;updateSideAvatar();$('#sideRole').textContent=state.user.roles.map(r=>r.name).join(' · ');
    const portalMode=$('#portalMode');if(portalMode)portalMode.textContent=isCoach?'COACH SPACE':'ADMIN CONTROL';
    const dashboardLabel=$('#nav [data-view="dashboard"] span');if(dashboardLabel)dashboardLabel.textContent=isCoach?'Today':'Overview';
    const bookingLabel=$('#nav [data-view="bookings"] span');if(bookingLabel)bookingLabel.textContent=isCoach?'My attendees':'Bookings';
    const classesLabel=$('#nav [data-view="classes"] span');if(classesLabel)classesLabel.textContent=isCoach?'My schedule':'Classes & schedule';
    $$('#nav [data-perm]').forEach(b=>b.hidden=!has(b.dataset.perm));
    $$('#nav [data-coach-only]').forEach(b=>b.hidden=!state.user.coach);
    $$('#nav button').forEach(b=>b.onclick=()=>switchView(b.dataset.view));
    const firstVisible=$$('#nav button').find(button=>!button.hidden);switchView(firstVisible?.dataset.view||'dashboard');
  }
  async function switchView(view){state.view=view;$$('#nav button').forEach(b=>b.classList.toggle('active',b.dataset.view===view));$('.sidebar').classList.remove('open');const isCoach=state.user?.portal==='/coach';let [ey,title]=titles[view]||['',''];if(isCoach){const coachTitles={dashboard:['COACH SPACE','Today'],bookings:['ATTENDEES','My attendees'],classes:['SCHEDULE','My schedule'],profile:['PROFILE','My profile']};if(coachTitles[view])[ey,title]=coachTitles[view]}$('#pageEyebrow').textContent=ey;$('#pageTitle').textContent=title;$('#view').innerHTML='<div class="panel"><div class="empty">Loading…</div></div>';try{await render(view)}catch(e){$('#view').innerHTML=`<div class="panel"><div class="empty">${esc(e.message)}</div></div>`}}
  function updateSideAvatar(){const el=$('#sideAvatar'),coach=state.user?.coach;if(coach?.photo_url){el.classList.add('has-photo');el.innerHTML=`<img src="${esc(coach.photo_url)}" alt="${esc(coach.display_name)}">`}else{el.classList.remove('has-photo');el.textContent=(state.user?.first_name?.[0]||state.user?.email?.[0]||'C').toUpperCase()}}
  async function render(v){if(v==='dashboard')return dashboard();if(v==='bookings')return bookings();if(v==='customers')return customers();if(v==='classes')return classes();if(v==='coaches')return coachManager();if(v==='finance')return finance();if(v==='mindbodyusage')return mindbodyUsage();if(v==='shoporders')return shopOrders();if(v==='roles')return roles();if(v==='uploads')return uploads();if(v==='profile')return profile();return procenter()}

  async function mindbodyUsage(query='days=7'){
    if(!has('finance.view'))return;
    const d=await api('/api/staff/mindbody/usage-history?'+query);
    if(state.view!=='mindbodyusage')return;
    const num=n=>Number(n||0).toLocaleString(locale());
    const usd=n=>new Intl.NumberFormat(locale(),{style:'currency',currency:'USD'}).format(Number(n)||0);
    const q=new URLSearchParams(query);
    const filters='<div class="panel"><div style="display:flex;gap:8px;flex-wrap:wrap;align-items:end">'+[1,7,30,90].map(n=>'<button class="secondary" data-usage-days="'+n+'" aria-pressed="'+(q.get('days')===String(n))+'">'+(n===1?'24 hours':n+' days')+'</button>').join('')+'<label>From (Berlin)<input type="date" id="usageFrom" value="'+esc(q.get('start')||'')+'"></label><label>Through (Berlin)<input type="date" id="usageTo" value="'+esc(q.get('end')||'')+'"></label><button class="secondary" id="usageApply">Apply</button><button class="secondary" id="usageRefresh">Refresh</button><button class="secondary" id="usageExport" '+(!d.available?'disabled':'')+'>CSV / Excel</button></div></div>';
    const metric=(label,value,detail)=>'<article class="metric"><span>'+esc(label)+'</span><b>'+esc(value)+'</b><small>'+esc(detail)+'</small></article>';
    let body='<div class="panel"><p>Monitoring is not available yet. No requests to Mindbody are made by this report.</p></div>';
    if(d.available){
      const warning=d.partial_history||d.storage_error||d.dropped_this_process||d.pending?'Some data may be incomplete or pending. ':'';
      const max=Math.max(1,...d.by_day.map(x=>x.calls));
      const daily=d.by_day.map(x=>'<div style="display:grid;grid-template-columns:100px 1fr 70px;gap:10px;align-items:center;margin:8px 0"><small>'+esc(x.date)+'</small><div style="height:8px;background:#ddd;border-radius:4px;overflow:hidden"><div style="height:100%;background:#666;width:'+Math.round(x.calls/max*100)+'%"></div></div><b style="text-align:right">'+num(x.calls)+'</b></div>').join('');
      const rows=d.details.map(x=>'<tr><td>'+esc(x.method+' '+x.endpoint)+'</td><td>'+esc(x.source)+'</td><td>'+esc(x.outcome)+'</td><td>'+(x.retry?'Yes':'No')+'</td><td>'+num(x.calls)+'</td><td>'+usd(x.calls*d.rate_usd)+'</td></tr>').join('');
      body='<div class="metrics">'+metric('API ATTEMPTS',num(d.total),'Persisted local attempts')+metric('ESTIMATED COST',usd(d.estimated_usd),'Illustrative $0.002 / attempt')+metric('FAILED',num(d.failed),'HTTP / transport / decode errors')+metric('RETRIES',num(d.retries),'Explicit transport retries')+'</div><div class="panel"><p>'+esc(warning)+'Collection started '+esc(dt(d.started_at))+'. Window: '+esc(dt(d.from_utc))+' – '+esc(dt(d.to_utc))+'. Pending: '+num(d.pending)+'. Dropped in current process: '+num(d.dropped_this_process)+'. Only instrumented Classy requests; not a Mindbody invoice. Abrupt termination can lose unflushed data.</p></div><div class="panel"><h3>Daily attempts · Europe/Berlin</h3>'+(daily||'<p>No recorded calls for this period.</p>')+'</div><div class="panel"><h3>Endpoint & origin breakdown</h3><div style="overflow:auto"><table><thead><tr><th>Endpoint</th><th>Origin</th><th>Outcome</th><th>Retry</th><th>Calls</th><th>Est. USD</th></tr></thead><tbody>'+rows+'</tbody></table></div></div>';
    }
    $('#view').innerHTML=filters+body;
    const run=q=>mindbodyUsage(q).catch(e=>{if(state.view==='mindbodyusage')toast(e.message)});
    $$('[data-usage-days]').forEach(b=>b.onclick=()=>run('days='+b.dataset.usageDays));
    $('#usageRefresh').onclick=()=>run(query);
    $('#usageApply').onclick=()=>{const a=$('#usageFrom').value,b=$('#usageTo').value;if(!a||!b||a>b)return toast('Choose a valid date range');run(new URLSearchParams({start:a,end:b}).toString())};
    $('#usageExport').onclick=()=>{
      if(!d.available)return;
      const csv=[['Method','Endpoint','Origin','Outcome','Retry','Calls','Estimated USD'],...d.details.map(x=>[x.method,x.endpoint,x.source,x.outcome,x.retry?'yes':'no',x.calls,(x.calls*d.rate_usd).toFixed(3)])].map(row=>row.map(v=>'"'+String(v).replace(/"/g,'""')+'"').join(',')).join('\r\n');
      const url=URL.createObjectURL(new Blob(['\uFEFF',csv],{type:'text/csv;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download='mindbody-api-usage.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
    };
  }

  async function dashboard(){
    const d=await api('/api/staff/dashboard');
    const isCoach=state.user?.portal==='/coach'||d.scope==='coach';
    let recent=[];if(has('bookings.view'))try{recent=(await api('/api/staff/bookings')).bookings.slice(0,6)}catch(_){}
    const firstName=state.user?.first_name||state.user?.coach?.display_name||'';
    const hero=isCoach
      ? `<section class="portal-hero coach-hero"><div><p class="kicker">COACH WORKSPACE</p><h2>${firstName?`Welcome, ${esc(firstName)}.`:'Your coaching day.'}</h2><p>Your schedule and attendees are scoped to your own classes. Mindbody remains the source of truth for live class data.</p></div><div class="portal-hero-actions"><button class="secondary" id="heroSchedule">My schedule</button><button class="primary compact" id="heroProfile">My profile</button></div></section>`
      : '<section class="portal-hero admin-hero"><div><p class="kicker">LIVE OPERATIONS</p><h2>Classy Control Center</h2><p>Bookings, customers, studios, coaches and revenue in one production workspace.</p></div><div class="portal-hero-status"><span><i></i> PRODUCTION LIVE</span><small>Mindbody + SumUp connected workflows</small></div></section>';
    const fourth=isCoach
      ? `<article class="metric"><span>PROFILE</span><b>${state.user?.coach?'Ready':'Setup'}</b><small>public coach profile</small></article>`
      : `<article class="metric"><span>${has('finance.view')?'REVENUE':'COACHES'}</span><b>${has('finance.view')?money(d.revenue_cents):d.coaches}</b><small>${has('finance.view')?'paid bookings':'active coaches'}</small></article>`;
    let prepaidAudit={total:0,rows:[],counts:{}};
    if(!isCoach&&has('finance.view')){
      try{prepaidAudit=await api('/api/staff/mindbody/prepaid-audit?limit=20')}catch(_){}
    }
    let settlementSettings={classy_prepaid_service_configured:false,classy_prepaid_auto_settlement_enabled:false};
    if(!isCoach&&has('finance.view')){
      try{settlementSettings=await api('/api/staff/mindbody/settlement-settings')}catch(_){}
    }
    const pendingMindbody = Array.isArray(d.mindbody_payment_attention) ? d.mindbody_payment_attention : [];
    const mindbodyWarning = !isCoach && pendingMindbody.length ? `<section class="panel" role="status" style="border:2px solid #b45309;margin-bottom:18px">
      <div class="panel-head"><div><p class="kicker">MINDBODY ZAHLUNGSABGLEICH</p>
      <h2>${pendingMindbody.length} bereits bezahlte Buchungen müssen geprüft werden</h2>
      <p>Diese Gäste haben über SumUp bezahlt. In Mindbody steht die Bezahlung noch aus. Bei Preiszuordnungsfehlern muss die Preisoption 1 Class für den betreffenden Kurs in Mindbody freigegeben werden. Bitte nicht erneut kassieren.</p></div></div>
      <div style="padding:0 18px 15px">${pendingMindbody.slice(0,12).map(r => `<p style="margin:5px 0"><strong>${esc(r.customer_name)}</strong> · ${esc(new Date(r.starts_at).toLocaleString('de-DE',{timeZone:'Europe/Berlin',dateStyle:'short',timeStyle:'short'}))} · ${r.status==='pricing_setup'?'Preisoption nicht freigegeben':'Zahlungsabgleich offen'} ${r.status==='pricing_setup'&&has('bookings.manage')?'<button class="secondary" type="button" data-retry-sumup="'+Number(r.order_id)+'">Nach Tarif-Freigabe erneut abgleichen</button>':''} <small data-sumup-result="${Number(r.order_id)}"></small></p>`).join('')}</div>
    </section>` : '';
    const prepaidWarning=!isCoach&&Number(prepaidAudit.total)>0 ? `<section class="panel" role="status" style="margin-bottom:18px">
      <div class="panel-head"><div><p class="kicker">CLASSY VORAUSBEZAHLTE BUCHUNGEN</p>
      <h2>${prepaidAudit.total} mit Classy Credits bezahlte Buchungen: Mindbody Zahlung noch nicht verifiziert</h2>
      <p>Das Website-Guthaben wurde lokal verwendet, die Mindbody Platzreservierung ist aber kein Nachweis einer bezahlten Mindbody Leistung. Bitte keine doppelte Zahlung auslösen. Die Einzelprüfung liest nur die jeweilige Kursliste; keine Buchung oder Zahlungsänderung.</p>
      <p><b>${settlementSettings.classy_prepaid_auto_settlement_enabled?'Classy Abgleich aktiv':'Classy Abgleich noch nicht freigegeben'}</b> · ${settlementSettings.classy_prepaid_service_configured?'Private 0-Euro-Tarifoption erkannt':'Mindbody benötigt einen eigenen nicht öffentlich verkaufbaren Classy Prepaid Tarif (0 EUR, eine Einheit) für alle relevanten Kursprogramme.'}</p>
      <small>Class Credit: ${Number(prepaidAudit.counts?.class_credit||0)} · Stundenpaket: ${Number(prepaidAudit.counts?.hour_pass||0)} · 50 Kurse: ${Number(prepaidAudit.counts?.class_pack50||0)}</small></div></div>
      <div style="padding:0 18px 15px">${(prepaidAudit.rows||[]).slice(0,12).map(r=>`<p style="margin:8px 0"><b>${esc(r.customer_name)}</b> · ${esc(new Date(r.starts_at).toLocaleString('de-DE',{timeZone:'Europe/Berlin',dateStyle:'short',timeStyle:'short'}))} · ${esc(r.payment_method)} <button type="button" class="secondary" data-verify-prepaid="${Number(r.booking_id)}" ${r.can_verify_provider?'':'disabled'}>Mindbody prüfen</button> ${settlementSettings.classy_prepaid_auto_settlement_enabled&&has('bookings.manage')?'<button type="button" class="secondary" data-settle-prepaid="'+Number(r.booking_id)+'">Mit Classy Prepaid abgleichen</button>':''} <small data-prepaid-result="${Number(r.booking_id)}"></small></p>`).join('')}</div>
    </section>` : '';
    $('#view').innerHTML=`${mindbodyWarning}${prepaidWarning}${hero}<div class="cards"><article class="metric"><span>${isCoach?'MY ACTIVE BOOKINGS':'ACTIVE BOOKINGS'}</span><b>${d.active_bookings}</b><small>${d.imported_bookings} Mindbody · ${d.live_bookings} Website</small></article><article class="metric"><span>${isCoach?'MY UPCOMING CLASSES':'UPCOMING CLASSES'}</span><b>${d.upcoming_classes}</b><small>${isCoach?'assigned to you':'in the system'}</small></article><article class="metric"><span>NEW TODAY</span><b>${d.today_bookings}</b><small>${isCoach?'for your classes':'bookings today'}</small></article>${fourth}</div><section class="panel"><div class="panel-head"><div><p class="kicker">${isCoach?'YOUR CLASSES':'LIVE ACTIVITY'}</p><h2>${isCoach?'Recent attendees':'Recent bookings'}</h2><p>${isCoach?'Only bookings linked to your classes are shown here.':'New website bookings appear here with customer details. Imported Mindbody bookings are mirrored with customer details when Mindbody exposes them, while the original source stays visible.'}</p></div>${has('bookings.view')?'<button class="secondary" id="allBookings">View all</button>':''}</div>${recent.length?bookingTable(recent,false):`<div class="empty">${isCoach?'No attendees for your classes yet.':'No new website bookings yet.'}</div>`}</section>`;
    document.querySelectorAll('[data-retry-sumup]').forEach(btn=>btn.addEventListener('click',async()=>{
      const id=Number(btn.dataset.retrySumup);
      if(!window.confirm('Nur den von SumUp bestätigten Auftrag nach erfolgter Mindbody Tarif-Freigabe erneut prüfen? Keinen Kunden nochmals belasten.'))return;
      const output=$('[data-sumup-result="'+id+'"]');
      btn.disabled=true;
      if(output)output.textContent='SumUp Zahlung und Mindbody Besuch werden geprüft…';
      try{
        const result=await api('/api/staff/mindbody/retry-sumup/'+id,{method:'POST'});
        if(output)output.textContent=result.mindbody_sale_verified?'Mindbody bestätigt bezahlt':'Weitere Prüfung: '+String(result.mindbody_sale_status||'');
      }catch(error){if(output)output.textContent='Prüfung fehlgeschlagen – kein automatischer Retry'}
      finally{btn.disabled=false}
    }));
    document.querySelectorAll('[data-verify-prepaid]').forEach(btn=>btn.addEventListener('click',async()=>{
      const id=Number(btn.dataset.verifyPrepaid);const result=$('[data-prepaid-result="'+id+'"]');
      btn.disabled=true;if(result)result.textContent='Lese Mindbody Kursliste…';
      try{const check=await api('/api/staff/mindbody/prepaid-audit/'+id);if(result)result.textContent=String(check.status).replaceAll('_',' ')+(check.service_name?' · '+check.service_name:'')}
      catch(error){if(result)result.textContent='Prüfung nicht verfügbar'}
      finally{btn.disabled=false}
    }));
    document.querySelectorAll('[data-settle-prepaid]').forEach(btn=>btn.addEventListener('click',async()=>{
      const id=Number(btn.dataset.settlePrepaid);
      if(!window.confirm('Nur den bereits bezahlten Classy Credit mit dem bestehenden Mindbody Besuch abgleichen? Es wird keine neue Zahlung eingezogen.'))return;
      const output=$('[data-prepaid-result="'+id+'"]');
      btn.disabled=true;
      if(output)output.textContent='Mindbody Test und VisitId Abgleich…';
      try{
        const result=await api('/api/staff/mindbody/reconcile-prepaid/'+id,{method:'POST'});
        if(output)output.textContent=String(result.status||'unknown').replaceAll('_',' ');
      }catch(error){if(output)output.textContent='Abgleich fehlgeschlagen – bitte prüfen'}
      finally{btn.disabled=false}
    }));
    $('#allBookings')?.addEventListener('click',()=>switchView('bookings'));
    $('#heroSchedule')?.addEventListener('click',()=>switchView('classes'));
    $('#heroProfile')?.addEventListener('click',()=>switchView('profile'));
  }

  function bookingTable(rows,manage=true){
    const body=rows.map(b=>{
      const customer='<button type="button" class="customer-profile-link" data-customer-profile data-email="'+esc(b.email||'')+'" data-mb="'+esc(b.mindbody_client_id||'')+'" data-name="'+esc(b.customer_name||b.email||'Customer')+'"><b>'+esc(b.customer_name||b.email)+'</b><small>'+esc(b.email)+'</small></button>';
      const action=manage&&has('bookings.manage')&&b.source!=='mindbody'?'<button class="secondary" data-booking="'+b.id+'" data-status="'+(b.status==='reserved'?'cancelled':'reserved')+'">'+(b.status==='reserved'?'Cancel':'Activate')+'</button>':'';
      return '<div class="trow"><div>'+customer+'</div><div><b>'+esc(b.class_name)+'</b><small>'+esc(b.reference)+'</small></div><div><b>'+esc(b.studio)+'</b><small>'+dt(b.starts_at)+'</small></div><div><b>'+(b.source==='mindbody'?'Mindbody':'Website')+'</b><small>'+esc(b.mindbody_sync_status||'')+'</small></div><div><span class="status '+esc(b.status)+'">'+esc(b.status)+'</span><small>'+esc(b.payment_status)+(b.mindbody_sync_error?' · sync error':'')+'</small></div><div>'+action+'</div></div>';
    }).join('');
    return '<div class="table"><div class="trow head"><span>CUSTOMER</span><span>CLASS</span><span>STUDIO / TIME</span><span>SOURCE</span><span>STATUS</span><span></span></div>'+body+'</div>';
  }
  async function bookings(){const d=await api('/api/staff/bookings');let mb={};try{mb=await api('/api/staff/mindbody/status')}catch(_){}$('#view').innerHTML=`<section class="panel"><div class="panel-head"><div><p class="kicker">MINDBODY MIRROR</p><h2>${mb.configured?'Live two-way sync':'Setup required'}</h2><p>${mb.last_synced_at?'Last sync '+dt(mb.last_synced_at):'Waiting for first live sync'} · ${mb.pending||0} pending · ${mb.failed||0} failed</p></div>${has('bookings.manage')?'<button class="secondary" id="syncMindbody">Sync now</button>':''}</div></section><section class="panel"><div class="panel-head"><div><p class="kicker">BOOKING MANAGEMENT</p><h2>Website & Mindbody bookings</h2><p>${d.bookings.length} mirrored entries · customer, source, payment and sync state.</p></div></div>${d.bookings.length?bookingTable(d.bookings):'<div class="empty">No bookings yet.</div>'}</section>`;$('#syncMindbody')?.addEventListener('click',async()=>{await api('/api/staff/mindbody/sync',{method:'POST'});toast('Mindbody sync queued')});$$('[data-booking]').forEach(b=>b.onclick=async()=>{await api(`/api/staff/bookings/${b.dataset.booking}`,{method:'PATCH',body:JSON.stringify({status:b.dataset.status})});toast('Booking updated');bookings()})}

  async function customers(){
    const d=await api('/api/staff/customers?limit=50&offset=0&include_accounts=true');
    let sales=[];try{sales=(await api('/api/staff/class-passes')).sales}catch(_){}
    const localAccounts=d.local_accounts||[];
    const customerOptions=localAccounts.map(x=>`<option value="${x.id}">${esc([x.first_name,x.last_name].filter(Boolean).join(' ')||x.email)} · ${esc(x.email)}</option>`).join('');
    const counts=d.counts||{};
    const mindbodyCount=(counts.mindbody||0)+(counts.both||0);
    const loginCount=Number(counts.classy_logins||0);

    const passPanel=has('customers.manage')?`<section class="panel pass-sale-panel"><div class="panel-head"><div><p class="kicker">ON-SITE SALES</p><h2>Sell a 10-Class Pass</h2><p>Class Credits are assigned to Classy customer accounts. Mindbody-only profiles remain visible in the same customer directory without creating an artificial login.</p></div></div><div class="pass-sale-grid"><label>PASS TYPE<select id="passMode"><option value="account">For customer account</option><option value="gift">As a gift code</option></select></label><label>PAYMENT<select id="passPayment"><option value="cash">Cash</option><option value="card">Card</option><option value="bank_transfer">Bank transfer</option><option value="other">Other</option></select></label><label id="passCustomerLabel">CUSTOMER<input id="passCustomerSearch" type="search" aria-label="Search customer" placeholder="Search name or email…" autocomplete="off" style="width:100%;min-width:0"><select id="passCustomer"><option value="">Choose customer</option>${customerOptions}</select></label><div class="pass-summary"><span>10 CLASS CREDITS</span><b>219 € · 10 bookings</b><small>Valid across all Classy studios.</small></div><button class="primary" id="sellPass">Complete on-site sale</button></div><div id="passResult"></div>${sales.length?`<details class="pass-history"><summary>Recent passes</summary>${sales.slice(0,8).map(s=>`<div><span>${s.mode==='gift'?'Gift code':'Customer account'}</span><b>${esc(s.code||'10 credits assigned')}</b><small>${money(s.amount_cents)} · ${esc(s.payment_method)} · ${dt(s.created_at)}</small></div>`).join('')}</details>`:''}</section>`:'';

    $('#view').innerHTML=`${passPanel}
    <section class="panel customer-directory-panel">
      <div class="panel-head"><div><p class="kicker">CUSTOMER DIRECTORY</p><h2>Customers</h2><p>Classy and Mindbody profiles live in the same list. Source stays visible on every profile.</p></div><button class="secondary" id="refreshMindbodyCustomers">Refresh Mindbody</button></div>
      <div class="list-toolbar customer-toolbar"><input id="customerSearch" type="search" placeholder="Search name, email, phone or Mindbody ID…"><select id="customerSourceFilter" aria-label="Filter customer source"><option value="">All sources</option><option value="Classy">Classy</option><option value="Mindbody">Mindbody</option><option value="Classy + Mindbody">Classy + Mindbody</option></select><select id="customerStateFilter" aria-label="Filter customer status"><option value="">All statuses</option><option value="active">Active</option><option value="inactive">Inactive</option></select><span id="customerCount"></span></div>
      <div id="customerDirectory"></div>
      <div class="customer-directory-pager" id="customerPager"><button class="secondary" type="button" id="customerPrev">← Previous</button><span id="customerPage"></span><button class="secondary" type="button" id="customerNext">Next →</button></div>
    </section>
    <details class="panel customer-statistics"><summary>Customer statistics</summary><div class="cards">
      <article class="metric"><span>ALL CUSTOMERS</span><b>${Number(counts.total||0).toLocaleString()}</b><small>one unified directory</small></article>
      <article class="metric"><span>MINDBODY</span><b>${mindbodyCount}</b><small>provider profiles</small></article>
      <article class="metric"><span>CLASSY LOGINS</span><b>${loginCount}</b><small>customer accounts</small></article>
      <article class="metric"><span>BOOKINGS</span><b>${Number(counts.bookings||0).toLocaleString()}</b><small>linked across both sources</small></article>
    </div></details>`;

    const customerRows=rows=>{
      if(!rows.length)return '<div class="empty">No matching customers.</div>';
      return `<div class="table customer-directory"><div class="trow head"><span>CUSTOMER</span><span>CONTACT</span><span>SOURCE</span><span>BOOKINGS</span><span>PROFILE</span><span></span></div>${rows.map(x=>{
        const name=[x.first_name,x.last_name].filter(Boolean).join(' ')||x.email||`Mindbody ${x.mindbody_client_id||''}`;
        const contact=x.email||x.phone||'No contact exposed';
        const sourceClass=x.source==='Mindbody'?'mindbody':x.source==='Classy + Mindbody'?'both':'classy';
        const sourceLabel=x.source||'Classy';
        const secondary=x.phone&&x.email?x.phone:(x.birth_date?`DOB ${x.birth_date}`:'—');
        const providerState=x.provider_status||((x.provider_active??x.is_active)?'Active':'Inactive');
        return `<div class="trow">
          <div><button type="button" class="customer-profile-link" data-customer-profile data-local-id="${x.local_id||''}" data-email="${esc(x.email||'')}" data-mb="${esc(x.mindbody_client_id||'')}" data-name="${esc(name)}"><b>${esc(name)}</b><small>${esc(contact)}</small></button></div>
          <div><b>${esc(secondary)}</b><small>${x.home_location?esc(x.home_location):x.client_type?esc(x.client_type):''}</small></div>
          <div><span class="source-badge ${sourceClass}">${esc(sourceLabel)}</span><small>${x.mindbody_client_id?`MB ${esc(x.mindbody_client_id)}`:x.has_login?'Classy account':''}</small></div>
          <div><b>${Number(x.active_bookings||0)} active</b><small>${Number(x.booking_count||0)} total</small></div>
          <div><b>${x.has_login?`${Number(x.credits||0)} credits`:esc(providerState)}</b><small>${x.birth_date?esc(x.birth_date):x.has_login?'login enabled':'provider profile'}</small></div>
          <div class="actions">
            ${x.mindbody_client_id?`<button class="secondary" data-mb-customer="${esc(x.mindbody_client_id)}">Details</button>`:''}
            ${x.local_id&&has('customers.manage')?`<button class="secondary" data-credit="${x.local_id}" data-current="${Number(x.credits||0)}">Credits</button><button class="${x.is_active?'danger':'secondary'}" data-customer-state="${x.local_id}" data-active="${x.is_active?'0':'1'}">${x.is_active?'Disable':'Activate'}</button>`:''}
          </div>
        </div>`
      }).join('')}</div>`
    };

    const wireRows=()=>{
      $$('[data-credit]').forEach(button=>button.onclick=async()=>{const value=prompt('New Class Credit balance',button.dataset.current);if(value===null)return;const credits=Number(value);if(!Number.isInteger(credits)||credits<0)return toast('Enter a valid number');await api(`/api/staff/customers/${button.dataset.credit}`,{method:'PATCH',body:JSON.stringify({credits})});toast('Credits updated');loadDirectory()});
      $$('[data-customer-state]').forEach(button=>button.onclick=async()=>{await api(`/api/staff/customers/${button.dataset.customerState}`,{method:'PATCH',body:JSON.stringify({is_active:button.dataset.active==='1'})});toast('Customer status updated');loadDirectory()});
      $$('[data-mb-customer]').forEach(button=>{button.onclick=()=>mindbodyCustomerModal(button.dataset.mbCustomer,d.customers.find(x=>String(x.mindbody_client_id)===String(button.dataset.mbCustomer)))})
    };
    const pageState={q:'',source:'',status:'',offset:0,limit:Number(d.limit||50),total:Number(d.filtered_total||0),loading:false};
    let current=d;
    const renderRows=payload=>{
      current=payload;
      const rows=payload.customers||[];
      pageState.total=Number(payload.filtered_total||0);
      pageState.offset=Number(payload.offset||0);
      pageState.limit=Number(payload.limit||50);
      $('#customerDirectory').innerHTML=customerRows(rows);
      const from=pageState.total?pageState.offset+1:0,to=Math.min(pageState.offset+rows.length,pageState.total);
      $('#customerCount').textContent=from+'–'+to+' of '+pageState.total.toLocaleString();
      const page=Math.floor(pageState.offset/pageState.limit)+1,pages=Math.max(1,Math.ceil(pageState.total/pageState.limit));
      $('#customerPage').textContent='Page '+page+' / '+pages;
      $('#customerPrev').disabled=pageState.loading||pageState.offset<=0;
      $('#customerNext').disabled=pageState.loading||pageState.offset+pageState.limit>=pageState.total;
      $('#customerPager').hidden=pageState.total<=pageState.limit;
      wireRows()
    };
    const loadDirectory=async(reset=false)=>{
      if(pageState.loading)return;
      if(reset)pageState.offset=0;
      pageState.loading=true;
      $('#customerDirectory')?.classList.add('is-loading');
      try{
        const params=new URLSearchParams({limit:String(pageState.limit),offset:String(pageState.offset)});
        if(pageState.q)params.set('q',pageState.q);
        if(pageState.source)params.set('source',pageState.source);
        if(pageState.status)params.set('status',pageState.status);
        renderRows(await api('/api/staff/customers?'+params.toString()))
      }catch(error){toast(error.message)}
      finally{pageState.loading=false;$('#customerDirectory')?.classList.remove('is-loading');if(current)renderRows(current)}
    };
    renderRows(d);
    let searchTimer=0;
    $('#customerSearch')?.addEventListener('input',event=>{pageState.q=event.target.value.trim();clearTimeout(searchTimer);searchTimer=setTimeout(()=>loadDirectory(true),280)});
    $('#customerSourceFilter')?.addEventListener('change',event=>{pageState.source=event.target.value;loadDirectory(true)});
    $('#customerStateFilter')?.addEventListener('change',event=>{pageState.status=event.target.value;loadDirectory(true)});
    $('#customerPrev')?.addEventListener('click',()=>{pageState.offset=Math.max(0,pageState.offset-pageState.limit);loadDirectory()});
    $('#customerNext')?.addEventListener('click',()=>{pageState.offset+=pageState.limit;loadDirectory()});

    $('#refreshMindbodyCustomers')?.addEventListener('click',async()=>{
      const button=$('#refreshMindbodyCustomers'),old=button.textContent;
      try{
        button.disabled=true;button.textContent='Syncing…';
        await api('/api/staff/mindbody/customers/sync',{method:'POST'});
        toast('Mindbody customer refresh started');
        setTimeout(()=>{if(state.view==='customers')customers()},4500)
      }catch(error){toast(error.message);button.disabled=false;button.textContent=old}
    });

    const passSearch=$('#passCustomerSearch'),passSelect=$('#passCustomer');
    const passOptions=passSelect?Array.from(passSelect.options).slice(1).map(option=>({value:option.value,label:option.textContent})):[];
    passSearch?.addEventListener('input',()=>{
      const query=passSearch.value.trim().toLocaleLowerCase(),selected=passSelect.value;
      const matches=passOptions.filter(option=>option.label.toLocaleLowerCase().includes(query));
      passSelect.replaceChildren(new Option('Choose customer',''),...matches.map(option=>new Option(option.label,option.value)));
      if(matches.some(option=>option.value===selected))passSelect.value=selected;
    });
    $('#passMode')?.addEventListener('change',()=>{$('#passCustomerLabel').hidden=$('#passMode').value==='gift'});
    $('#sellPass')?.addEventListener('click',async()=>{
      const button=$('#sellPass');
      if(button.disabled)return;
      const mode=$('#passMode').value,payment_method=$('#passPayment').value,customer_id=mode==='account'?Number($('#passCustomer').value):null;
      if(mode==='account'&&!customer_id)return toast('Choose a Classy customer account');
      const credits=Number($('#passCredits')?.value||10),price=$('#passAmount'),raw=price?.value??'219.00',amount_cents=Math.round(Number(raw)*100);
      if(!raw.trim()||!Number.isFinite(amount_cents)||amount_cents<0||price&&!price.checkValidity())return toast('Enter a valid price');
      button.disabled=true;
      try{
        const result=await api('/api/staff/class-passes/sell',{method:'POST',body:JSON.stringify({mode,customer_id,payment_method,credits,amount_cents})});
        const sale=result.sale,count=Number(sale.credits||credits);
        $('#passResult').innerHTML=mode==='gift'?`<div class="voucher-result"><span>GIFT CODE CREATED</span><b>${esc(sale.code)}</b><p>Give this code to the recipient. It adds ${count} credits after redemption.</p><button class="secondary" id="copyVoucher">Copy code</button></div>`:`<div class="voucher-result success"><span>PASS ASSIGNED</span><b>${count} credits added</b><p>The customer now has ${sale.balance} available credits.</p></div>`;
        $('#copyVoucher')?.addEventListener('click',async()=>{await navigator.clipboard.writeText(sale.code);toast('Code copied')});
        toast('Class credits sold');
        loadDirectory()
      }catch(error){toast(error.message)}
      finally{button.disabled=false}
    })
  }

  async function customerProfileModal({email='',mindbodyClientId='',localId='',name='Customer'}={}){
    const old=document.querySelector('.customer-profile-modal');if(old)old.remove();
    const wrap=document.createElement('div');wrap.className='modal-wrap photo-editor-backdrop customer-profile-modal';
    wrap.innerHTML='<div class="panel modal customer-detail-card"><div class="panel-head"><div><p class="kicker">CUSTOMER PROFILE</p><h2>'+esc(name||'Customer')+'</h2><p>Loading unified Classy and Mindbody profile…</p></div><button class="secondary" data-close>×</button></div><div class="empty">Loading…</div></div>';
    document.body.appendChild(wrap);
    const close=()=>wrap.remove();$$('[data-close]',wrap).forEach(button=>button.onclick=close);wrap.onclick=event=>{if(event.target===wrap)close()};
    const params=new URLSearchParams();if(email)params.set('email',email);if(mindbodyClientId)params.set('mindbody_client_id',mindbodyClientId);if(localId)params.set('local_id',localId);
    try{
      const payload=await api('/api/staff/customer-profile?'+params.toString()),x=payload.customer||{},bookings=payload.bookings||[];
      const fullName=[x.first_name,x.last_name].filter(Boolean).join(' ')||x.email||name||'Customer';
      const active=x.source==='Mindbody'?x.provider_active:x.is_active;
      const history=bookings.length?'<div class="table"><div class="trow head"><span>CLASS</span><span>STUDIO</span><span>DATE</span><span>SOURCE</span><span>STATUS</span><span>PAYMENT</span></div>'+bookings.map(b=>'<div class="trow"><b>'+esc(b.class_name)+'</b><span>'+esc(b.studio)+'</span><small>'+dt(b.starts_at)+'</small><span>'+(b.source==='mindbody'?'Mindbody':'Website')+'</span><span class="status '+esc(b.status)+'">'+esc(b.status)+'</span><small>'+esc(b.payment_status)+'</small></div>').join('')+'</div>':'<div class="empty">No booking history yet.</div>';
      const card=wrap.querySelector('.customer-detail-card');
      card.innerHTML='<div class="panel-head"><div><p class="kicker">'+esc(x.source||'CUSTOMER')+'</p><h2>'+esc(fullName)+'</h2><p>'+Number(x.booking_count||0)+' bookings · '+Number(x.active_bookings||0)+' active</p></div><button class="secondary" data-close>×</button></div>'+
        '<div class="customer-detail-grid"><div><span>EMAIL</span><b>'+esc(x.email||'—')+'</b></div><div><span>PHONE</span><b>'+esc(x.phone||'—')+'</b></div><div><span>DATE OF BIRTH</span><b>'+esc(x.birth_date||'—')+'</b></div><div><span>STATUS</span><b>'+(active?'Active':'Inactive')+'</b></div><div><span>SOURCE</span><b>'+esc(x.source||'—')+'</b></div><div><span>MINDBODY ID</span><b>'+esc(x.mindbody_client_id||'—')+'</b></div><div><span>CLASSY CREDITS</span><b>'+(x.has_login?Number(x.credits||0):'—')+'</b></div><div><span>MINDBODY BALANCE</span><b>'+esc(x.account_balance||'—')+'</b></div><div><span>CLIENT TYPE</span><b>'+esc(x.client_type||'—')+'</b></div><div><span>HOME LOCATION</span><b>'+esc(x.home_location||'—')+'</b></div></div>'+
        (x.mindbody_client_id?'<div class="customer-profile-actions"><button class="secondary" type="button" id="liveMindbodyProfile">Live Mindbody details</button></div>':'')+
        '<div class="customer-profile-history"><div class="panel-head compact"><div><p class="kicker">HISTORY</p><h3>Recent bookings</h3></div></div>'+history+'</div>';
      if(payload.shop_orders){
        const orders=payload.shop_orders;
        card.insertAdjacentHTML('beforeend','<div class="customer-profile-history"><div class="panel-head compact"><div><p class="kicker">ONLINE PURCHASES</p><h3>Shop orders ('+orders.total+')</h3><p>Order allocation is not the current credit balance.</p></div><button type="button" class="secondary" id="customerShopOrders">View all</button></div>'+shopOrderTable(orders.orders)+'</div>');
        $('#customerShopOrders',wrap)?.addEventListener('click',()=>{shopOrderEmail=x.email||'';close();switchView('shoporders')});
      }
      $$('[data-close]',wrap).forEach(button=>button.onclick=close);
      $('#liveMindbodyProfile',wrap)?.addEventListener('click',()=>{close();mindbodyCustomerModal(x.mindbody_client_id,x)})
    }catch(error){const empty=wrap.querySelector('.empty');if(empty)empty.textContent=error.message||'Unable to load customer profile.'}
  }

  async function mindbodyCustomerModal(clientId,cached){
    const old=document.querySelector('.customer-detail-modal');if(old)old.remove();
    const wrap=document.createElement('div');wrap.className='modal-wrap photo-editor-backdrop customer-detail-modal';
    const cachedName=[cached?.first_name,cached?.last_name].filter(Boolean).join(' ')||cached?.email||`Mindbody ${clientId}`;
    wrap.innerHTML=`<div class="panel modal customer-detail-card"><div class="panel-head"><div><p class="kicker">MINDBODY CLIENT</p><h2>${esc(cachedName)}</h2><p>Loading complete provider profile…</p></div><button class="secondary" data-close>×</button></div><div class="empty">Loading…</div></div>`;
    document.body.appendChild(wrap);
    const close=()=>wrap.remove();$$('[data-close]',wrap).forEach(button=>button.onclick=close);wrap.onclick=e=>{if(e.target===wrap)close()};
    try{
      const payload=await api(`/api/staff/mindbody/customers/${encodeURIComponent(clientId)}`);
      const p=payload.Client||payload.client||payload;
      const type=typeof p.ClientType==='object'?(p.ClientType?.Name||''):(p.ClientType||p.clientType||cached?.client_type||'');
      const location=(p.HomeLocation?.Name||p.homeLocation?.name||cached?.home_location||'');
      const name=[p.FirstName||p.firstName||cached?.first_name,p.LastName||p.lastName||cached?.last_name].filter(Boolean).join(' ')||cachedName;
      const email=p.Email||p.email||cached?.email||'';
      const phone=p.MobilePhone||p.mobilePhone||p.Phone||p.phone||cached?.phone||'';
      const birth=p.BirthDate||p.birthDate||cached?.birth_date||'';
      const status=p.Status||p.status||cached?.provider_status||'';
      const balance=p.AccountBalance??p.accountBalance??cached?.account_balance??'';
      const memberships=payload.ClientMemberships||payload.clientMemberships||payload.Memberships||[];
      const visits=payload.Visits||payload.visits||payload.ClientVisits||[];
      const services=payload.ClientServices||payload.clientServices||payload.Services||[];
      const card=wrap.querySelector('.customer-detail-card');
      card.innerHTML=`<div class="panel-head"><div><p class="kicker">MINDBODY CLIENT · ${esc(clientId)}</p><h2>${esc(name)}</h2><p>Live profile details from Mindbody.</p></div><button class="secondary" data-close>×</button></div>
        <div class="customer-detail-grid">
          <div><span>EMAIL</span><b>${esc(email||'—')}</b></div><div><span>PHONE</span><b>${esc(phone||'—')}</b></div>
          <div><span>DATE OF BIRTH</span><b>${esc(birth||'—')}</b></div><div><span>STATUS</span><b>${esc(status||'—')}</b></div>
          <div><span>CLIENT TYPE</span><b>${esc(type||'—')}</b></div><div><span>HOME LOCATION</span><b>${esc(location||'—')}</b></div>
          <div><span>ACCOUNT BALANCE</span><b>${esc(String(balance||'—'))}</b></div><div><span>SOURCE</span><b>Mindbody</b></div>
        </div>
        <div class="customer-detail-summary"><span>${Array.isArray(memberships)?memberships.length:0} memberships</span><span>${Array.isArray(services)?services.length:0} services</span><span>${Array.isArray(visits)?visits.length:0} visits returned</span></div>
        <details class="provider-json"><summary>Provider details</summary><pre>${esc(JSON.stringify(payload,null,2))}</pre></details>`;
      $$('[data-close]',wrap).forEach(button=>button.onclick=close)
    }catch(error){
      const empty=wrap.querySelector('.empty');if(empty)empty.textContent=error.message||'Unable to load Mindbody profile.'
    }
  }


  async function classes(){
    const d=await api('/api/staff/classes');
    let catalog=null,mbStatus=null;
    try{catalog=await api('/api/staff/mindbody/catalog')}catch(_){}
    try{mbStatus=await api('/api/staff/mindbody/status')}catch(_){}
    let coachRows=[];
    if(has('coaches.view'))try{coachRows=(await api('/api/staff/coaches')).coaches}catch(_){}

    const providerReady=Boolean(catalog&&Array.isArray(catalog.class_descriptions)&&catalog.class_descriptions.length);
    const mindbodySource=Boolean(mbStatus?.configured||providerReady||d.classes.some(c=>c.mindbody_managed));
    const writeThroughReady=Boolean(mbStatus?.configured||providerReady);
    const coachSelect=coachRows.map(c=>`<option value="${c.id}">${esc(c.display_name)}</option>`).join('');
    const scheduleStudios=[...new Map(d.classes.map(c=>[String(c.studio||''),c.studio_name||c.studio||'Studio']).filter(x=>x[0])).entries()];
    const scheduleCoaches=[...new Map(d.classes.map(c=>[String(c.coach_id||''),c.coach||'Coach']).filter(x=>x[0])).entries()];
    const studioFilterOptions=scheduleStudios.map(([id,name])=>`<option value="${esc(id)}">${esc(name)}</option>`).join('');
    const coachFilterOptions=scheduleCoaches.map(([id,name])=>`<option value="${esc(id)}">${esc(name)}</option>`).join('');
    const descriptionOptions=providerReady
      ? catalog.class_descriptions.map(x=>`<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('')
      : '';
    const createCopy=providerReady
      ? 'Classes created here are written to Mindbody first and then mirrored back to Classy. Choose an existing Mindbody class type, studio, coach and schedule.'
      : 'Create one session or repeat it automatically every month.';

    $('#view').innerHTML=`${has('classes.create')&&(!mindbodySource||(writeThroughReady&&providerReady))?`<section class="panel provider-create-panel">
      <div class="panel-head"><div><p class="kicker">NEW SESSION</p><h2>Create class</h2><p>${createCopy}</p></div>${providerReady?'<span class="provider-chip mindbody">Mindbody write-through</span>':''}</div>
      ${providerReady?`<div class="provider-note"><b>Mindbody is the schedule source.</b><span>Creation and schedule changes are saved in Mindbody first. Class name and description come from the selected Mindbody Class Description.</span></div>`:''}
      <div class="form-grid">
        <label>STUDIO<select id="cStudio">${studioOptions}</select></label>
        ${providerReady
          ? `<label>MINDBODY CLASS<select id="cDescriptionId">${descriptionOptions}</select><small id="cDescriptionHint"></small></label>`
          : '<label>CLASS<input id="cTitle" value="Total Body"></label>'}
        ${providerReady?'':`<label>TYPE<select id="cType"><option>Reformer</option><option>Powerformer</option><option>Mat</option><option>Barre</option></select></label>`}
        ${has('classes.edit')?`<label>COACH<select id="cCoach"><option value="">No coach</option>${coachSelect}</select></label>`:''}
        <label>START<input id="cStart" type="datetime-local"></label>
        <label>DURATION<input id="cDuration" type="number" min="15" max="180" value="50"></label>
        <label>CAPACITY<input id="cCapacity" type="number" min="1" max="100" value="10"></label>
        <label>MONTHLY REPEAT<input id="cRepeat" type="number" min="1" max="36" value="1"><small>1 = once · 12 = once per month for 12 months</small></label>
        ${providerReady?'':`<label class="full">DESCRIPTION<textarea id="cDescription" rows="4" placeholder="What customers should know about this class"></textarea></label>`}
        <div><button class="primary" id="createClass">${providerReady?'Create in Mindbody':'Save class series'}</button></div>
      </div>
    </section>`:''}
    ${mindbodySource?`<section class="panel"><div class="panel-head"><div><p class="kicker">MINDBODY SCHEDULE</p><h2>${writeThroughReady?'Two way schedule management':'Mindbody schedule connected'}</h2><p>${writeThroughReady?'Create and supported schedule changes are written to Mindbody first, then mirrored back into Classy.':'Mindbody remains the source of truth. Class management is intentionally read only here while the integration is active.'}</p></div><span class="provider-chip mindbody">${writeThroughReady?'Two way':'Read only'}</span></div>${writeThroughReady?'<div class="provider-note"><b>Provider first safety.</b><span>Studio, coach, time, duration and capacity write through to Mindbody. Class name, type and description use the existing Mindbody Class Description.</span></div>':'<div class="provider-note"><b>No local fallback.</b><span>Create, edit and cancellation stay in Mindbody for now. The Classy write through capability remains in the backend so it can be enabled later.</span></div>'}</section>`:''}
    <section class="panel"><div class="panel-head"><div><p class="kicker">CENTRAL SCHEDULE</p><h2>Classes</h2><p>${d.classes.length} sessions in the Control Center. ${writeThroughReady?'Mindbody backed rows can be managed here with provider first writes. Use Edit to change trainer, studio, time, duration or capacity.':mindbodySource?'Schedule data is mirrored from Mindbody and is temporarily read only here.':'Manage the local Classy schedule here.'}</p></div></div>
      <div class="schedule-week-toolbar">
        <div class="schedule-week-nav"><button class="secondary" type="button" id="classWeekPrev">← Week</button><button class="secondary" type="button" id="classWeekToday">This week</button><button class="secondary" type="button" id="classWeekNext">Week →</button></div>
        <strong id="classWeekLabel"></strong>
        <select id="classStudioFilter" aria-label="Filter studio"><option value="">All studios</option>${studioFilterOptions}</select>
        <select id="classCoachFilter" aria-label="Filter coach"><option value="">All trainers</option>${coachFilterOptions}</select>
        <span id="classWeekCount"></span>
      </div>
      <div id="classScheduleTable">${classTable(d.classes,mindbodySource&&!writeThroughReady)}</div>
      <div class="empty" id="classWeekEmpty" hidden>No classes in this week.</div>
    </section>`;

    if($('#cStart')){
      const x=new Date(Date.now()+86400000);x.setMinutes(0,0,0);
      $('#cStart').value=new Date(x.getTime()-x.getTimezoneOffset()*60000).toISOString().slice(0,16)
    }

    let classWeekOffset=0;
    const mondayOfWeek=(offset=0)=>{
      const now=new Date(),day=(now.getDay()+6)%7;
      const start=new Date(now.getFullYear(),now.getMonth(),now.getDate()-day+(offset*7),0,0,0,0);
      return start
    };
    const applyClassWeek=()=>{
      const start=mondayOfWeek(classWeekOffset),end=new Date(start);end.setDate(end.getDate()+7);
      const studio=$('#classStudioFilter')?.value||'',coach=$('#classCoachFilter')?.value||'';
      let visible=0;
      $$('[data-class-row]').forEach(row=>{
        const when=new Date(row.dataset.start||0);
        const show=when>=start&&when<end&&(!studio||row.dataset.studio===studio)&&(!coach||row.dataset.coach===coach);
        row.hidden=!show;if(show)visible++
      });
      const fmt=new Intl.DateTimeFormat(locale(),{day:'2-digit',month:'short'});
      const fmtEnd=new Intl.DateTimeFormat(locale(),{day:'2-digit',month:'short',year:'numeric'});
      const last=new Date(end);last.setDate(last.getDate()-1);
      if($('#classWeekLabel'))$('#classWeekLabel').textContent=fmt.format(start)+' – '+fmtEnd.format(last);
      if($('#classWeekCount'))$('#classWeekCount').textContent=visible+' '+(document.documentElement.lang==='de'?'Kurse':'classes');
      if($('#classWeekEmpty'))$('#classWeekEmpty').hidden=visible>0;
      if($('#classWeekToday'))$('#classWeekToday').disabled=classWeekOffset===0
    };
    $('#classWeekPrev')?.addEventListener('click',()=>{classWeekOffset--;applyClassWeek()});
    $('#classWeekToday')?.addEventListener('click',()=>{classWeekOffset=0;applyClassWeek()});
    $('#classWeekNext')?.addEventListener('click',()=>{classWeekOffset++;applyClassWeek()});
    $('#classStudioFilter')?.addEventListener('change',applyClassWeek);
    $('#classCoachFilter')?.addEventListener('change',applyClassWeek);
    applyClassWeek();

    const syncDescriptionHint=()=>{
      if(!providerReady)return;
      const row=catalog.class_descriptions.find(x=>String(x.id)===String($('#cDescriptionId')?.value));
      const hint=$('#cDescriptionHint');
      if(hint)hint.textContent=row?.description||'Uses the existing Mindbody Class Description.'
    };
    $('#cDescriptionId')?.addEventListener('change',syncDescriptionHint);
    syncDescriptionHint();

    $('#createClass')?.addEventListener('click',async()=>{
      const button=$('#createClass'),old=button.textContent;
      try{
        button.disabled=true;button.textContent=providerReady?'Creating in Mindbody…':'Saving…';
        const selected=providerReady?catalog.class_descriptions.find(x=>String(x.id)===String($('#cDescriptionId').value)):null;
        const body={
          studio_id:$('#cStudio').value,
          title:providerReady?(selected?.name||'Class'):$('#cTitle').value,
          description:providerReady?(selected?.description||''):($('#cDescription')?.value||''),
          class_type:providerReady?'Reformer':$('#cType').value,
          mindbody_class_description_id:providerReady?Number($('#cDescriptionId').value):null,
          coach_id:$('#cCoach')?.value?Number($('#cCoach').value):null,
          starts_at:new Date($('#cStart').value).toISOString(),
          duration:Number($('#cDuration').value),
          capacity:Number($('#cCapacity').value),
          repeat_months:Number($('#cRepeat').value)
        };
        const result=await api('/api/staff/classes',{method:'POST',body:JSON.stringify(body)});
        toast(result.mindbody?`${result.created_count} Mindbody schedule${result.created_count===1?'':'s'} created`:`${result.created_count} class${result.created_count===1?'':'es'} saved`);
        classes()
      }catch(error){
        const msg={
          mindbody_class_description_required:'Choose an existing Mindbody class type.',
          mindbody_coach_required:'Choose a coach before creating the class.',
          mindbody_coach_not_synced:'This coach is not synced to Mindbody yet. Run sync and try again.',
          mindbody_location_mapping_failed:'The selected studio could not be mapped to a Mindbody location.'
        }[error.message]||error.message;
        toast(msg)
      }finally{if(button?.isConnected){button.disabled=false;button.textContent=old}}
    });

    $$('[data-edit-class]').forEach(b=>b.onclick=()=>classModal(d.classes.find(c=>c.id===Number(b.dataset.editClass)),coachRows));
    $$('[data-delete-class]').forEach(b=>b.onclick=async()=>{
      if(!confirm('Cancel this class?'))return;
      await api(`/api/staff/classes/${b.dataset.deleteClass}`,{method:'DELETE'});
      toast('Class cancelled');classes()
    })
  }

  function classModal(c,coaches){
    const old=document.querySelector('.modal-wrap');if(old)old.remove();
    const local=new Date(new Date(c.starts_at).getTime()-new Date(c.starts_at).getTimezoneOffset()*60000).toISOString().slice(0,16);
    const w=document.createElement('div');w.className='modal-wrap';w.style.cssText='position:fixed;inset:0;z-index:80;background:rgba(0,0,0,.55);display:grid;place-items:center;padding:16px';
    w.innerHTML=`<div class="panel modal" style="width:min(760px,100%);margin:0"><div class="panel-head"><div><p class="kicker">EDIT SESSION</p><h2>Edit class</h2>${c.mindbody_managed?'<p>Studio, coach, time, duration and capacity are written to Mindbody first. The class name, type and description remain managed by the Mindbody Class Description.</p>':''}</div><button class="secondary" id="ecClose">×</button></div>
      ${c.mindbody_managed?'<div class="provider-note"><b>Mindbody write-through</b><span>If this class belongs to a recurring Mindbody schedule, schedule-level changes can affect the series. You will see the scope after saving.</span></div>':''}
      <div class="form-grid">
        <label>STUDIO<select id="ecStudio">${studioOptions}</select></label>
        <label>CLASS<input id="ecTitle" value="${esc(c.name)}" ${c.mindbody_managed?'disabled':''}></label>
        <label>TYPE<select id="ecType" ${c.mindbody_managed?'disabled':''}><option>Reformer</option><option>Powerformer</option><option>Mat</option><option>Barre</option></select></label>
        ${has('classes.edit')?`<label>COACH<select id="ecCoach"><option value="">No coach</option>${coaches.map(x=>`<option value="${x.id}">${esc(x.display_name)}</option>`).join('')}</select></label>`:''}
        <label>START<input id="ecStart" type="datetime-local" value="${local}"></label>
        <label>DURATION<input id="ecDuration" type="number" value="${c.duration}"></label>
        <label>CAPACITY<input id="ecCapacity" type="number" value="${c.capacity}"></label>
        <label class="full">DESCRIPTION<textarea id="ecDescription" rows="5" ${c.mindbody_managed?'disabled':''}>${esc(c.description||'')}</textarea></label>
      </div><button class="primary" id="ecSave">${c.mindbody_managed?'Save to Mindbody':'Save changes'}</button></div>`;
    document.body.appendChild(w);
    $('#ecStudio',w).value=c.studio;$('#ecType',w).value=c.type;if($('#ecCoach',w))$('#ecCoach',w).value=c.coach_id||'';
    $('#ecClose',w).onclick=()=>w.remove();
    $('#ecSave',w).onclick=async()=>{
      if(c.mindbody_managed&&!confirm('This change will be written to Mindbody and may affect the recurring schedule. Continue?'))return;
      const button=$('#ecSave',w),oldLabel=button.textContent;
      try{
        button.disabled=true;button.textContent=c.mindbody_managed?'Updating Mindbody…':'Saving…';
        const result=await api(`/api/staff/classes/${c.id}`,{method:'PATCH',body:JSON.stringify({
          studio_id:$('#ecStudio',w).value,
          title:$('#ecTitle',w).value,
          description:$('#ecDescription',w).value,
          class_type:$('#ecType',w).value,
          coach_id:$('#ecCoach',w)?.value?Number($('#ecCoach',w).value):c.coach_id,
          starts_at:new Date($('#ecStart',w).value).toISOString(),
          duration:Number($('#ecDuration',w).value),
          capacity:Number($('#ecCapacity',w).value),
          repeat_months:1
        })});
        w.remove();
        toast(result.mindbody?(result.mindbody_scope==='series'?'Mindbody series updated':'Mindbody class updated'):'Class updated');
        classes()
      }catch(error){toast(error.message);button.disabled=false;button.textContent=oldLabel}
    }
  }

  function classTable(rows,readOnly=false){return `<div class="table schedule-managed-table" data-no-collection="1"><div class="trow head"><span>CLASS</span><span>STUDIO</span><span>START</span><span>COACH</span><span>CAPACITY</span><span></span></div>${rows.map(c=>`<div class="trow" data-class-row data-start="${esc(c.starts_at)}" data-studio="${esc(c.studio||'')}" data-coach="${esc(c.coach_id||'')}"><div><b>${esc(c.name)}</b><small>${esc(c.type)}${c.mindbody_managed?' · Mindbody':''}${c.description?` · ${esc(c.description)}`:''}</small></div><div><b>${esc(c.studio_name)}</b><small>${esc(c.status)}</small></div><div><b>${dt(c.starts_at)}</b><small>${c.duration} Min.</small></div><div><b>${esc(c.coach)}</b></div><div><b>${c.reserved}/${c.capacity}</b><small>${c.spots} available</small></div><div class="actions">${!readOnly&&(has('classes.edit')||has('classes.edit_own'))&&c.status==='active'?`<button class="secondary" data-edit-class="${c.id}">Edit</button>`:''}${!readOnly&&has('classes.delete')&&c.status==='active'?`<button class="danger" data-delete-class="${c.id}">Cancel</button>`:''}</div></div>`).join('')}</div>`}



  async function coachManager(){
    const data=await api('/api/staff/coaches');let rolesData={roles:[]},users=[];
    if(has('users.manage')){rolesData=await api('/api/staff/roles');users=(await api('/api/staff/users')).users}
    state.roles=rolesData.roles;
    const roleChecks=rolesData.roles.map(r=>`<label class="perm"><input type="checkbox" name="newRole" value="${r.id}" ${r.name==='Coach'?'checked':''}><span><b>${esc(r.name)}</b><br><small>${esc(r.description)}</small></span></label>`).join('');
    const roster=data.coaches.map(coach=>`<article class="coach-admin-card">${coachAvatar(coach,true)}<div class="coach-card-copy"><div class="coach-card-title"><div><h3>${esc(coach.display_name)}</h3><p>${esc(coach.email||'No login connected')}</p><div class="coach-language-badges">${coachLanguageBadges(coach)}</div></div><span class="status ${coach.active?'active':'cancelled'}">${coach.active?'Active':'Inactive'}</span></div><p class="coach-bio">${esc(coach.bio||'No coach bio yet.')}</p><div class="actions">${has('coaches.manage')?`<button class="primary compact" data-coach-photo="${coach.id}">${coach.photo_url?'Change photo':'Add photo'}</button><button class="secondary" data-coach-edit="${coach.id}">Edit profile</button>${coach.photo_url?`<button class="danger" data-coach-remove-photo="${coach.id}">Remove photo</button>`:''}`:''}${has('users.manage')?coach.email?`<button class="secondary" data-coach-reset="${coach.id}">Reset password</button>`:`<button class="primary compact" data-coach-account="${coach.id}">Create login</button>`:''}</div></div></article>`).join('');
    $('#view').innerHTML=`${has('users.manage')?`<section class="panel"><div class="panel-head"><div><p class="kicker">TEAM</p><h2>Add coach / team member</h2><p>Create the login first, then add and crop the profile photo from the coach card.</p></div></div><div class="form-grid"><label>COACH NAME<input id="uCoachName"></label><label>FIRST NAME<input id="uFirst"></label><label>LAST NAME<input id="uLast"></label><label>EMAIL<input id="uEmail" type="email"></label><label>START PASSWORD<input id="uPass" type="password" placeholder="At least 8 characters"></label><label class="password-toggle"><input type="checkbox" data-password-toggle="#uPass"> Show password</label><div class="full">${coachLanguagePicker('uCoachLanguage')}</div></div><div class="permission-grid">${roleChecks}</div><button class="primary" id="createUser">Create team member</button></section>`:''}<section class="panel"><div class="panel-head"><div><p class="kicker">COACH ROSTER</p><h2>Coach profiles</h2><p>${data.coaches.length} profiles · photos are used across the schedule and booking flow.</p></div></div><div class="coach-roster-grid">${roster||'<div class="empty">No coaches yet.</div>'}</div></section>${has('users.manage')?`<section class="panel"><div class="panel-head"><div><p class="kicker">ACCESS</p><h2>Team access</h2><p>Assign roles and permissions independently from coach profiles.</p></div></div>${users.map(u=>`<div class="user-row"><div><b>${esc([u.first_name,u.last_name].filter(Boolean).join(' ')||u.email)}</b><small>${esc(u.roles.map(r=>r.name).join(' · ')||'No role')}</small></div><span class="status ${u.is_active?'active':''}">${u.is_active?'Active':'Disabled'}</span><button class="secondary" data-user-role="${u.id}">Access</button></div>`).join('')}</section>`:''}`;
    $('#createUser')?.addEventListener('click',async()=>{try{const role_ids=$$('input[name="newRole"]:checked').map(x=>Number(x.value));await api('/api/staff/users',{method:'POST',body:JSON.stringify({email:$('#uEmail').value,password:$('#uPass').value,first_name:$('#uFirst').value,last_name:$('#uLast').value,coach_name:$('#uCoachName').value,coach_photo:'',coach_languages:selectedCoachLanguages('uCoachLanguage'),role_ids})});toast('Team member created');coachManager()}catch(error){toast(error.message)}});
    $$('[data-user-role]').forEach(button=>button.onclick=()=>roleModal(users.find(user=>user.id===Number(button.dataset.userRole))));
    $$('[data-coach-photo]').forEach(button=>{const coach=data.coaches.find(item=>item.id===Number(button.dataset.coachPhoto));button.onclick=()=>openPhotoEditor({coach,uploadPath:`/api/staff/coaches/${coach.id}/photo`,deletePath:`/api/staff/coaches/${coach.id}/photo`,onSaved:coachManager})});
    $$('[data-coach-edit]').forEach(button=>{const coach=data.coaches.find(item=>item.id===Number(button.dataset.coachEdit));button.onclick=()=>editCoachProfile(coach)});
    $$('[data-coach-remove-photo]').forEach(button=>button.onclick=async()=>{if(!confirm('Remove this profile photo?'))return;await api(`/api/staff/coaches/${button.dataset.coachRemovePhoto}/photo`,{method:'DELETE'});toast('Photo removed');coachManager()});
    $$('[data-coach-account]').forEach(button=>{const coach=data.coaches.find(item=>item.id===Number(button.dataset.coachAccount));button.onclick=()=>coachAccountModal(coach)});
    $$('[data-coach-reset]').forEach(button=>{const coach=data.coaches.find(item=>item.id===Number(button.dataset.coachReset));button.onclick=()=>coachPasswordResetModal(coach)});
  }

  async function profile(){
    const coach=await api('/api/staff/profile');
    $('#view').innerHTML=`<section class="panel coach-profile-layout"><div class="coach-profile-photo">${coachAvatar(coach,true)}<button class="primary" id="profilePhoto">${coach.photo_url?'Change photo':'Add profile photo'}</button>${coach.photo_url?'<button class="danger" id="profilePhotoRemove">Remove photo</button>':''}<small>JPG, PNG or WebP · maximum 5 MB</small></div><div class="coach-profile-form"><p class="kicker">PUBLIC PROFILE</p><h2>Your coach profile</h2><p>This name, bio and photo can appear in the public schedule and booking experience.</p><label>DISPLAY NAME<input id="profileName" value="${esc(coach.display_name)}"></label>${coachLanguagePicker('profileLanguage',coach)}<label>BIO<textarea id="profileBio" rows="7" maxlength="2000" placeholder="Tell clients about your training style and experience.">${esc(coach.bio||'')}</textarea></label><button class="primary" id="profileSave">Save profile</button><div class="profile-security"><p class="kicker">SECURITY</p><h3>Change password</h3><label>CURRENT PASSWORD<input id="currentPassword" type="password" autocomplete="current-password"></label><label>NEW PASSWORD<input id="newPassword" type="password" autocomplete="new-password" placeholder="At least 8 characters"></label><label>CONFIRM NEW PASSWORD<input id="confirmPassword" type="password" autocomplete="new-password"></label><label class="password-toggle"><input type="checkbox" data-password-toggle="#currentPassword,#newPassword,#confirmPassword"> Show passwords</label><button class="secondary" id="passwordSave">Update password</button></div></div></section>`;
    $('#profileSave').onclick=async()=>{try{const updated=await api('/api/staff/profile',{method:'PATCH',body:JSON.stringify({display_name:$('#profileName').value,bio:$('#profileBio').value,languages:selectedCoachLanguages('profileLanguage')})});state.user.coach=updated;updateSideAvatar();toast('Profile saved');profile()}catch(error){toast(error.message)}};
    $('#profilePhoto').onclick=()=>openPhotoEditor({coach,uploadPath:'/api/staff/profile/photo',deletePath:'/api/staff/profile/photo',onSaved:updated=>{state.user.coach=updated;updateSideAvatar();profile()}});
    $('#profilePhotoRemove')?.addEventListener('click',async()=>{if(!confirm('Remove your profile photo?'))return;const updated=await api('/api/staff/profile/photo',{method:'DELETE'});state.user.coach=updated;updateSideAvatar();toast('Photo removed');profile()});
    $('#passwordSave').onclick=async()=>{const current=$('#currentPassword').value,next=$('#newPassword').value,confirmPassword=$('#confirmPassword').value;if(next.length<8)return toast('Use at least 8 characters');if(next!==confirmPassword)return toast('New passwords do not match');try{await api('/api/staff/change-password',{method:'POST',body:JSON.stringify({current_password:current,new_password:next})});toast('Password updated');$('#currentPassword').value=$('#newPassword').value=$('#confirmPassword').value=''}catch(error){toast(error.message==='current_password_invalid'?'Current password is incorrect':error.message)}};
  }

  function coachAccountModal(coach){
    const names=coach.display_name.trim().split(/\s+/),first=names.shift()||'',last=names.join(' '),wrap=document.createElement('div');wrap.className='modal-wrap photo-editor-backdrop';wrap.innerHTML=`<div class="panel modal coach-edit-modal"><div class="panel-head"><div><p class="kicker">COACH LOGIN</p><h2>Create login</h2><p>${esc(coach.display_name)} will use this email and password at the main Login page.</p></div><button class="secondary" data-close>×</button></div><div class="form-stack"><label>EMAIL<input id="coachLoginEmail" type="email" autocomplete="off"></label><label>START PASSWORD<input id="coachLoginPassword" type="password" autocomplete="new-password" placeholder="At least 8 characters"></label><label class="password-toggle"><input type="checkbox" data-password-toggle="#coachLoginPassword"> Show password</label><div class="form-grid"><label>FIRST NAME<input id="coachLoginFirst" value="${esc(first)}"></label><label>LAST NAME<input id="coachLoginLast" value="${esc(last)}"></label></div><p class="photo-editor-message" aria-live="polite"></p></div><div class="photo-editor-actions"><button class="secondary" data-close>Cancel</button><button class="primary" id="coachLoginSave">Create account</button></div></div>`;document.body.appendChild(wrap);const close=()=>wrap.remove();$$('[data-close]',wrap).forEach(button=>button.onclick=close);wrap.onclick=event=>{if(event.target===wrap)close()};$('#coachLoginSave',wrap).onclick=async()=>{const message=$('.photo-editor-message',wrap),button=$('#coachLoginSave',wrap);try{button.disabled=true;await api(`/api/staff/coaches/${coach.id}/account`,{method:'POST',body:JSON.stringify({email:$('#coachLoginEmail',wrap).value,password:$('#coachLoginPassword',wrap).value,first_name:$('#coachLoginFirst',wrap).value,last_name:$('#coachLoginLast',wrap).value})});close();toast('Coach login created');coachManager()}catch(error){message.textContent={email_exists:'This email already has an account.',password_too_short:'Password must be at least 8 characters.'}[error.message]||error.message;button.disabled=false}};
  }

  function coachPasswordResetModal(coach){
    const wrap=document.createElement('div');wrap.className='modal-wrap photo-editor-backdrop';wrap.innerHTML=`<div class="panel modal coach-edit-modal"><div class="panel-head"><div><p class="kicker">SECURITY</p><h2>Reset password</h2><p>${esc(coach.display_name)} · ${esc(coach.email)}</p></div><button class="secondary" data-close>×</button></div><div class="form-stack"><label>NEW PASSWORD<input id="coachResetPassword" type="password" autocomplete="new-password" placeholder="At least 8 characters"></label><label>CONFIRM PASSWORD<input id="coachResetConfirm" type="password" autocomplete="new-password"></label><label class="password-toggle"><input type="checkbox" data-password-toggle="#coachResetPassword,#coachResetConfirm"> Show passwords</label><p class="photo-editor-message" aria-live="polite"></p></div><div class="photo-editor-actions"><button class="secondary" data-close>Cancel</button><button class="primary" id="coachResetSave">Set new password</button></div></div>`;document.body.appendChild(wrap);const close=()=>wrap.remove();$$('[data-close]',wrap).forEach(button=>button.onclick=close);wrap.onclick=event=>{if(event.target===wrap)close()};$('#coachResetSave',wrap).onclick=async()=>{const password=$('#coachResetPassword',wrap).value,message=$('.photo-editor-message',wrap);if(password!==$('#coachResetConfirm',wrap).value){message.textContent='Passwords do not match.';return}try{await api(`/api/staff/coaches/${coach.id}/reset-password`,{method:'POST',body:JSON.stringify({new_password:password})});close();toast('Coach password reset')}catch(error){message.textContent=error.message==='password_too_short'?'Password must be at least 8 characters.':error.message}};
  }

  function editCoachProfile(coach){
    const wrap=document.createElement('div');wrap.className='modal-wrap photo-editor-backdrop';wrap.innerHTML=`<div class="panel modal coach-edit-modal"><div class="panel-head"><div><p class="kicker">COACH PROFILE</p><h2>Edit ${esc(coach.display_name)}</h2></div><button class="secondary" data-close>×</button></div><div class="form-stack"><label>DISPLAY NAME<input id="editCoachName" value="${esc(coach.display_name)}"></label>${coachLanguagePicker('editCoachLanguage',coach)}<label>BIO<textarea id="editCoachBio" rows="6" maxlength="2000">${esc(coach.bio||'')}</textarea></label><label class="toggle-row"><input id="editCoachActive" type="checkbox" ${coach.active?'checked':''}> <span>Active public profile</span></label></div><div class="photo-editor-actions"><button class="secondary" data-close>Cancel</button><button class="primary" id="editCoachSave">Save profile</button></div></div>`;document.body.appendChild(wrap);
    const close=()=>wrap.remove();$$('[data-close]',wrap).forEach(button=>button.onclick=close);wrap.addEventListener('click',event=>{if(event.target===wrap)close()});
    $('#editCoachSave',wrap).onclick=async()=>{try{await api(`/api/staff/coaches/${coach.id}`,{method:'PATCH',body:JSON.stringify({display_name:$('#editCoachName',wrap).value,bio:$('#editCoachBio',wrap).value,languages:selectedCoachLanguages('editCoachLanguage',wrap),active:$('#editCoachActive',wrap).checked})});close();toast('Coach profile saved');coachManager()}catch(error){toast(error.message)}};
  }

  function openPhotoEditor({coach,uploadPath,deletePath,onSaved}){
    const wrap=document.createElement('div');wrap.className='photo-editor-backdrop';wrap.innerHTML=`<section class="photo-editor" role="dialog" aria-modal="true" aria-label="Edit profile photo"><div class="photo-editor-head"><div><p class="kicker">PROFILE PHOTO</p><h2>${esc(coach.display_name)}</h2></div><button class="secondary" data-close aria-label="Close">×</button></div><div class="photo-editor-body"><aside class="photo-current"><span>Current photo</span>${coachAvatar(coach,true)}<p>Choose a new image, drag it to reposition, then use zoom for a clean square crop.</p></aside><div class="crop-workspace"><label class="photo-picker"><input id="photoFile" type="file" accept="image/jpeg,image/png,image/webp"><span>Choose JPG, PNG or WebP</span><small>Maximum file size: 5 MB</small></label><div class="crop-stage"><canvas id="cropCanvas" width="640" height="640" aria-label="Photo crop preview"></canvas><div class="crop-placeholder"><b>Photo preview</b><span>Select an image to start</span></div></div><label class="zoom-control">ZOOM<input id="photoZoom" type="range" min="1" max="3" value="1" step="0.01" disabled></label><p class="photo-editor-message" aria-live="polite"></p></div></div><div class="photo-editor-actions">${coach.photo_url?'<button class="danger" id="photoDelete">Remove current</button>':'<span></span>'}<div><button class="secondary" data-close>Cancel</button><button class="primary" id="photoSave" disabled>Save photo</button></div></div></section>`;document.body.appendChild(wrap);
    const canvas=$('#cropCanvas',wrap),ctx=canvas.getContext('2d'),fileInput=$('#photoFile',wrap),zoom=$('#photoZoom',wrap),save=$('#photoSave',wrap),message=$('.photo-editor-message',wrap),placeholder=$('.crop-placeholder',wrap);let image=null,objectUrl='',offsetX=0,offsetY=0,dragging=false,lastX=0,lastY=0;
    const close=()=>{if(objectUrl)URL.revokeObjectURL(objectUrl);wrap.remove()};$$('[data-close]',wrap).forEach(button=>button.onclick=close);wrap.onclick=event=>{if(event.target===wrap)close()};
    const bounds=()=>{if(!image)return null;const scale=Math.max(canvas.width/image.naturalWidth,canvas.height/image.naturalHeight)*Number(zoom.value),width=image.naturalWidth*scale,height=image.naturalHeight*scale,maxX=Math.max(0,(width-canvas.width)/2),maxY=Math.max(0,(height-canvas.height)/2);offsetX=Math.max(-maxX,Math.min(maxX,offsetX));offsetY=Math.max(-maxY,Math.min(maxY,offsetY));return{scale,width,height}};
    const draw=()=>{const size=bounds();if(!size)return;ctx.clearRect(0,0,canvas.width,canvas.height);ctx.drawImage(image,(canvas.width-size.width)/2+offsetX,(canvas.height-size.height)/2+offsetY,size.width,size.height)};
    const errorText=error=>({unsupported_image:'Please select a JPG, PNG or WebP image.',image_too_large:'The image must be smaller than 5 MB.',empty_image:'The selected image is empty.'}[error]||error||'Could not save this image.');
    fileInput.onchange=()=>{const file=fileInput.files?.[0];message.textContent='';if(!file)return;if(file.size>5*1024*1024){message.textContent=errorText('image_too_large');fileInput.value='';return}if(!['image/jpeg','image/png','image/webp'].includes(file.type)){message.textContent=errorText('unsupported_image');fileInput.value='';return}if(objectUrl)URL.revokeObjectURL(objectUrl);objectUrl=URL.createObjectURL(file);const selected=new Image();selected.onload=()=>{image=selected;offsetX=offsetY=0;zoom.value='1';zoom.disabled=false;save.disabled=false;placeholder.hidden=true;draw()};selected.onerror=()=>{message.textContent='This image could not be read.';save.disabled=true};selected.src=objectUrl};
    zoom.oninput=draw;canvas.onpointerdown=event=>{if(!image)return;dragging=true;lastX=event.clientX;lastY=event.clientY;canvas.setPointerCapture(event.pointerId)};canvas.onpointermove=event=>{if(!dragging)return;const factor=canvas.width/canvas.getBoundingClientRect().width;offsetX+=(event.clientX-lastX)*factor;offsetY+=(event.clientY-lastY)*factor;lastX=event.clientX;lastY=event.clientY;draw()};canvas.onpointerup=canvas.onpointercancel=()=>{dragging=false};
    save.onclick=()=>{if(!image)return;save.disabled=true;save.textContent='Saving…';canvas.toBlob(async blob=>{try{if(!blob)throw new Error('unsupported_image');const form=new FormData();form.append('file',blob,'coach-profile.webp');const updated=await api(uploadPath,{method:'POST',body:form});toast('Profile photo saved');close();await onSaved(updated)}catch(error){message.textContent=errorText(error.message);save.disabled=false;save.textContent='Save photo'}},'image/webp',.9)};
    $('#photoDelete',wrap)?.addEventListener('click',async()=>{if(!confirm('Remove this profile photo?'))return;try{const updated=await api(deletePath,{method:'DELETE'});toast('Photo removed');close();await onSaved(updated)}catch(error){message.textContent=errorText(error.message)}});
  }

  async function coaches(){const c=await api('/api/staff/coaches');let rolesData={roles:[]},users=[];if(has('users.manage')){rolesData=await api('/api/staff/roles');users=(await api('/api/staff/users')).users}state.roles=rolesData.roles;const roleChecks=rolesData.roles.map(r=>`<label class="perm"><input type="checkbox" name="newRole" value="${r.id}" ${r.name==='Coach'?'checked':''}><span><b>${esc(r.name)}</b><br><small>${esc(r.description)}</small></span></label>`).join('');$('#view').innerHTML=`${has('users.manage')?`<section class="panel"><div class="panel-head"><div><p class="kicker">TEAM</p><h2>Add coach / team member</h2><p>Create a login and assign roles immediately.</p></div></div><div class="form-grid"><label>COACH NAME<input id="uCoachName"></label><label>FIRST NAME<input id="uFirst"></label><label>LAST NAME<input id="uLast"></label><label>EMAIL<input id="uEmail" type="email"></label><label>START PASSWORD<input id="uPass" type="password" placeholder="At least 8 characters"></label><label class="password-toggle"><input type="checkbox" data-password-toggle="#uPass"> Show password</label><label>PHOTO URL<input id="uPhoto" placeholder="optional"></label></div><div class="permission-grid">${roleChecks}</div><button class="primary" id="createUser">Create team member</button></section>`:''}<section class="panel"><div class="panel-head"><div><p class="kicker">COACH ROSTER</p><h2>Coaches</h2><p>${c.coaches.length} coach profiles.</p></div></div><div class="split"><div>${c.coaches.map(x=>`<div class="user-row"><div><b>${esc(x.display_name)}</b><small>${esc(x.email||'No login')}</small></div><span class="status ${x.active?'active':''}">${x.active?'Active':'Inactive'}</span><span></span></div>`).join('')||'<div class="empty">No coaches yet.</div>'}</div>${has('users.manage')?`<div><p class="kicker">ACCESS</p>${users.map(u=>`<div class="user-row"><div><b>${esc([u.first_name,u.last_name].filter(Boolean).join(' ')||u.email)}</b><small>${esc(u.roles.map(r=>r.name).join(' · ')||'No role')}</small></div><span class="status ${u.is_active?'active':''}">${u.is_active?'Active':'Disabled'}</span><button class="secondary" data-user-role="${u.id}">Access</button></div>`).join('')}</div>`:''}</div></section>`;$('#createUser')?.addEventListener('click',async()=>{const role_ids=$$('input[name="newRole"]:checked').map(x=>Number(x.value));await api('/api/staff/users',{method:'POST',body:JSON.stringify({email:$('#uEmail').value,password:$('#uPass').value,first_name:$('#uFirst').value,last_name:$('#uLast').value,coach_name:$('#uCoachName').value,coach_photo:$('#uPhoto').value,role_ids})});toast('Team member created');coaches()});$$('[data-user-role]').forEach(b=>b.onclick=()=>roleModal(users.find(u=>u.id===Number(b.dataset.userRole))))}
  function roleModal(u){const old=document.querySelector('.modal-wrap');if(old)old.remove();const w=document.createElement('div');w.className='modal-wrap';w.style.cssText='position:fixed;inset:0;z-index:80;background:rgba(0,0,0,.55);display:grid;place-items:center;padding:16px';w.innerHTML=`<div class="panel modal" style="width:min(560px,100%);margin:0"><div class="panel-head"><div><p class="kicker">ACCESS</p><h2>${esc(u.email)}</h2><p>Edit roles and access.</p></div><button class="secondary" id="mClose">×</button></div><div class="permission-grid">${state.roles.map(r=>`<label class="perm"><input type="checkbox" name="mRole" value="${r.id}" ${u.roles.some(x=>x.id===r.id)?'checked':''}><span><b>${esc(r.name)}</b><br><small>${esc(r.description)}</small></span></label>`).join('')}</div><label class="perm" style="margin-top:10px"><input id="mActive" type="checkbox" ${u.is_active?'checked':''}><span>User active</span></label><button class="primary" id="mSave">Save</button></div>`;document.body.appendChild(w);$('#mClose',w).onclick=()=>w.remove();$('#mSave',w).onclick=async()=>{await api(`/api/staff/users/${u.id}`,{method:'PATCH',body:JSON.stringify({role_ids:$$('input[name="mRole"]:checked',w).map(x=>Number(x.value)),is_active:$('#mActive',w).checked})});w.remove();toast('Access saved');coachManager()}}


  const shopAllocationLabels={fitness_reserved:'Fitness reserved · opens soon',credited:'Credited',missing_credit:'Paid · not credited',awaiting_account:'Paid · account missing',not_paid:'Not credited'};
  function shopOrderTable(orders){
    if(!orders.length)return '<div class="empty">No matching shop orders.</div>';
    return '<div style="overflow-x:auto"><div class="table" style="min-width:820px"><div class="trow head" style="grid-template-columns:1.8fr 1fr .8fr 1fr 1.3fr 1.1fr"><span>CUSTOMER / ORDER</span><span>AMOUNT</span><span>PURCHASE</span><span>PAYMENT</span><span>ALLOCATION</span><span>ORDER DATE</span></div>'+
      orders.map(o=>'<div class="trow" style="grid-template-columns:1.8fr 1fr .8fr 1fr 1.3fr 1.1fr"><div style="overflow-wrap:anywhere"><b>'+esc(o.customer_name||o.email)+'</b><small>'+esc(o.email)+'</small><small>'+esc(o.reference)+'</small></div><div><b>'+money(o.amount_cents)+'</b><small>'+esc(o.provider)+'</small></div><b>'+esc(o.unit==='minutes'?(o.quantity/60)+' h':o.quantity+' '+o.unit)+'</b><div><span class="status '+esc(o.status)+'">'+esc(o.status)+'</span></div><div><span class="status '+(['credited','fitness_reserved'].includes(o.allocation)?'active':o.allocation==='missing_credit'?'failed':o.allocation==='awaiting_account'?'pending':'')+'">'+esc(shopAllocationLabels[o.allocation]||o.allocation)+'</span><small>'+ (o.has_account?'Classy account exists':'No matching Classy account')+'</small></div><div><small>'+esc(dt(o.created_at))+'</small><small>Updated '+esc(dt(o.updated_at))+'</small></div></div>').join('')+'</div></div>';
  }
  let shopOrderEmail='';
  async function shopOrders(){
    if(!has('finance.view'))throw new Error('permission_denied');
    const initialEmail=shopOrderEmail;shopOrderEmail='';
    const root=$('#view');
    root.innerHTML=`<div id="shopOrderMetrics"></div><section class="panel"><div class="panel-head"><div><p class="kicker">ONLINE SALES</p><h2>Shop Orders</h2><p>Online package purchases from Classy's payment records. Payment status is recorded locally; no live provider check is performed.</p></div></div><form id="shopOrderFilters" class="list-toolbar customer-toolbar"><input type="search" id="shopOrderSearch" placeholder="Search name, email or order reference" aria-label="Search orders" maxlength="255" value="${esc(initialEmail)}"><select id="shopOrderStatus" aria-label="Payment or allocation status"><option value="">All statuses</option><option value="paid">Paid</option><option value="pending">Pending</option><option value="failed">Failed</option><option value="cancelled">Cancelled</option><option value="paid_uncredited">All paid / not credited</option><option value="missing_credit">Paid / missing credit</option><option value="awaiting_account">Paid / no account</option></select><button type="submit" class="secondary">Search</button><button type="button" class="secondary" id="shopOrderReset">Reset</button></form><div id="shopOrderRows"></div><div class="customer-directory-pager"><button class="secondary" id="shopOrderPrev">Previous</button><span id="shopOrderPage"></span><button class="secondary" id="shopOrderNext">Next</button></div></section>`;
    const search=$('#shopOrderSearch',root), status=$('#shopOrderStatus',root), rows=$('#shopOrderRows',root), metrics=$('#shopOrderMetrics',root), prev=$('#shopOrderPrev',root), next=$('#shopOrderNext',root), page=$('#shopOrderPage',root);
    let offset=0, sequence=0;const limit=50;
    async function load(){
      const request=++sequence;
      prev.disabled=next.disabled=true;rows.innerHTML='<div class="empty">Loading…</div>';page.textContent='';
      const params=new URLSearchParams({q:search.value.trim(),status:status.value,offset:String(offset),limit:String(limit)});
      try{
        const d=await api('/api/staff/shop-orders?'+params.toString());
        if(request!==sequence||state.view!=='shoporders'||!rows.isConnected)return;
        const s=d.summary;
        metrics.innerHTML=`<div class="cards"><article class="metric"><span>SHOP ORDERS</span><b>${s.total}</b><small>Matching search</small></article><article class="metric"><span>PAID</span><b>${s.paid}</b><small>Recorded payment</small></article><article class="metric"><span>PAID / MISSING CREDIT</span><b>${s.missing_credit}</b><small>Existing account · investigate</small></article><article class="metric"><span>PAID / NO ACCOUNT</span><b>${s.awaiting_account}</b><small>Check registration email</small></article></div>`+(s.missing_credit?'<section class="panel"><b class="status failed">Attention: '+s.missing_credit+' paid order(s) with an account have not been credited.</b> <button class="secondary" id="shopOrderAttention">Review orders</button></section>':'');
        $('#shopOrderAttention',metrics)?.addEventListener('click',()=>{status.value='missing_credit';offset=0;load()});
        rows.innerHTML=shopOrderTable(d.orders);
        page.textContent=d.total?(offset+1)+'–'+Math.min(offset+limit,d.total)+' of '+d.total:'0 orders';
        prev.disabled=offset===0;next.disabled=offset+limit>=d.total;
      }catch(e){if(request===sequence&&rows.isConnected)rows.innerHTML='<div class="empty">'+esc(e.message)+'</div>'}
    }
    $('#shopOrderFilters',root).onsubmit=e=>{e.preventDefault();offset=0;load()};
    $('#shopOrderReset',root).onclick=()=>{search.value='';status.value='';offset=0;load()};
    status.onchange=()=>{offset=0;load()};
    prev.onclick=()=>{offset=Math.max(0,offset-limit);load()};
    next.onclick=()=>{offset+=limit;load()};
    await load();
  }

  async function finance(){const d=await api('/api/staff/finance');$('#view').innerHTML=`<div class="cards"><article class="metric"><span>PAID REVENUE</span><b>${money(d.revenue_cents)}</b><small>confirmed payments</small></article><article class="metric"><span>PENDING</span><b>${money(d.pending_cents)}</b><small>not yet paid</small></article><article class="metric"><span>PAID BOOKINGS</span><b>${d.paid_bookings}</b><small>transactions</small></article><article class="metric"><span>PAYMENT STATUS</span><b style="font-size:22px">Ready</b><small>Provider connection is configured separately</small></article></div><section class="panel"><div class="panel-head"><div><p class="kicker">TRANSACTIONS</p><h2>Payments</h2><p>Financial overview generated from bookings.</p></div></div><div class="table"><div class="trow head"><span>REFERENCE</span><span>CUSTOMER</span><span>AMOUNT</span><span>METHOD</span><span>STATUS</span><span>TIME</span></div>${d.rows.map(x=>`<div class="trow"><b>${esc(x.reference)}</b><span>${esc(x.email)}</span><b>${money(x.amount_cents)}</b><span>${esc(x.payment_method||'—')}</span><span class="status ${esc(x.payment_status)}">${esc(x.payment_status)}</span><small>${dt(x.created_at)}</small></div>`).join('')}</div></section>`}

  async function roles(){const d=await api('/api/staff/roles');state.roles=d.roles;state.permissions=d.permissions;$('#view').innerHTML=`<section class="panel"><div class="panel-head"><div><p class="kicker">ROLE BUILDER</p><h2>Create / edit role</h2><p>Administrators can combine permissions with fine-grained control.</p></div><button class="secondary" id="clearRole">New role</button></div><input type="hidden" id="roleId"><div class="form-grid"><label>NAME<input id="roleName"></label><label class="wide">DESCRIPTION<input id="roleDescription"></label></div><div class="permission-grid">${d.permissions.map(p=>`<label class="perm"><input type="checkbox" name="perm" value="${p}"><span>${esc(p)}</span></label>`).join('')}</div><button class="primary" id="saveRole">Save role</button></section><section class="panel"><div class="panel-head"><div><p class="kicker">AVAILABLE ROLES</p><h2>Roles</h2></div></div>${d.roles.map(r=>`<div class="role-card"><div><h3>${esc(r.name)} ${r.system?'<span class="tag">SYSTEM</span>':''}</h3><p>${esc(r.description)}</p><div class="tags">${r.permissions.map(p=>`<span class="tag">${esc(p)}</span>`).join('')}</div></div><div class="actions"><button class="secondary" data-edit-role="${r.id}">Edit</button>${!r.system?`<button class="danger" data-delete-role="${r.id}">Delete</button>`:''}</div></div>`).join('')}</section>`;const clear=()=>{$('#roleId').value='';$('#roleName').value='';$('#roleDescription').value='';$$('input[name="perm"]').forEach(x=>x.checked=false)};$('#clearRole').onclick=clear;$$('[data-edit-role]').forEach(b=>b.onclick=()=>{const r=d.roles.find(x=>x.id===Number(b.dataset.editRole));$('#roleId').value=r.id;$('#roleName').value=r.name;$('#roleDescription').value=r.description;$$('input[name="perm"]').forEach(x=>x.checked=r.permissions.includes(x.value)||r.permissions.includes('*'));scrollTo({top:0,behavior:'smooth'})});$('#saveRole').onclick=async()=>{const id=$('#roleId').value,body={name:$('#roleName').value,description:$('#roleDescription').value,permissions:$$('input[name="perm"]:checked').map(x=>x.value)};await api(id?`/api/staff/roles/${id}`:'/api/staff/roles',{method:id?'PATCH':'POST',body:JSON.stringify(body)});toast('Role saved');roles()};$$('[data-delete-role]').forEach(b=>b.onclick=async()=>{if(!confirm('Delete this role?'))return;await api(`/api/staff/roles/${b.dataset.deleteRole}`,{method:'DELETE'});toast('Role deleted');roles()})}

  async function uploads(){const d=await api('/api/staff/uploads');$('#view').innerHTML=`<section class="panel"><div class="panel-head"><div><p class="kicker">SCHEDULE IMPORT</p><h2>Upload schedule</h2><p>CSV and XLSX files are imported as classes automatically. PDF files are stored for manual transfer.</p></div></div><div class="upload-zone"><b>Excel, CSV or PDF</b><p class="muted">Recommended columns: date, time, studio, class, coach and capacity.</p><input id="scheduleFile" type="file" accept=".csv,.xlsx,.xlsm,.pdf"><br><button class="primary" id="uploadSchedule">Upload and import</button></div></section><section class="panel"><div class="panel-head"><div><p class="kicker">IMPORT HISTORY</p><h2>Uploads</h2></div></div>${d.uploads.length?`<div class="table"><div class="trow head"><span>FILE</span><span>STATUS</span><span>IMPORTED</span><span>DATE</span><span></span><span></span></div>${d.uploads.map(x=>`<div class="trow"><b>${esc(x.filename)}</b><span class="status ${x.status.includes('imported')?'active':''}">${esc(x.status)}</span><b>${x.imported_rows}</b><small>${dt(x.created_at)}</small><span></span><span></span></div>`).join('')}</div>`:'<div class="empty">No uploads yet.</div>'}</section>`;$('#uploadSchedule').onclick=async()=>{const f=$('#scheduleFile').files[0];if(!f)return toast('Choose a file');const fd=new FormData();fd.append('file',f);const r=await api('/api/staff/uploads/schedule',{method:'POST',body:fd});toast(r.imported_rows?`${r.imported_rows} classes imported`:'File saved');uploads()}}

  function procenter(){const modules=[
    ['MAIL','Email Marketing','Customer segments, automated campaigns, win-back flows, birthday journeys and targeted class-drop campaigns.'],
    ['APP','Branded App & Push','A dedicated iOS and Android app powered by the same customer accounts, with push reminders, class drops and wallet passes.'],
    ['AI','AI Schedule Optimizer','Forecast demand and recommend better times, coaches, capacity levels or additional classes automatically.'],
    ['CRM','Retention & Churn Radar','Identify inactive customers, declining visit frequency and members at risk of leaving, then launch targeted win-back actions.'],
    ['AUTO','WhatsApp & SMS Automation','Automate confirmations, waitlist updates, reminders, no-show flows and personalised messages.'],
    ['DATA','Advanced Analytics','Compare studios, measure coach performance, view occupancy heatmaps, cohorts, LTV, no-show rates and revenue forecasts.'],
    ['LOYALTY','Loyalty & Referral','Points, challenges, streaks, referrals, vouchers and personalised rewards for loyal customers.'],
    ['B2B','Corporate Memberships','Company packages, employer subsidies, team allowances, central billing and B2B reporting.'],
    ['YIELD','Smart Pricing & Offers','Off-peak offers, last-minute spots, dynamic packs and targeted upgrades without manual pricing work.']
  ];$('#view').innerHTML=`<section class="panel pro-hero"><div><p class="kicker">CLASSY GROWTH SUITE</p><h2>More than administration.</h2><p>Optional growth modules that can be activated individually later. Core operations stay simple while Pro adds automation, analytics and customer retention.</p></div><span class="pro">ROADMAP</span></section><div class="pro-grid">${modules.map((m,i)=>`<article class="pro-module"><div class="pro-module-top"><span>${m[0]}</span><i>${String(i+1).padStart(2,'0')}</i></div><h3>${m[1]}</h3><p>${m[2]}</p><div><span class="pro">PRO</span><button type="button" disabled>Locked</button></div></article>`).join('')}</div>`}

  init();
})();
