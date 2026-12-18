const $ = (id) => document.getElementById(id);
let appState = null;
let lastOutcome = null;
let lastSearchOutcome = null;
let rejectedActions = [];

const actorNames = {shuttle:"Winter shuttle", photographer:"Photographer", coordinator:"Ceremony coordinator", caterer:"Catering team", couple:"Couple", venue_manager:"Venue manager"};
const labels = {arrival:"Guest arrival", photos:"Wedding portraits", ceremony:"Ceremony", catering:"Catering service", speeches:"Speeches", teardown:"Venue close"};
const describeStatus = {OPTIMAL:"All candidates were checked; this is the lowest-cost feasible recovery.",FEASIBLE:"A safe candidate was found, but the search did not prove it is the best possible.",INFEASIBLE:"The complete search proved that no safe recovery exists.",SEARCH_EXHAUSTED:"The search budget ended before finding a feasible candidate."};
function escapeHtml(value){return String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}

async function refresh(){
  try { const {response:res,data}=await window.PursuitHttp.requestJson('/api/state',{cache:'no-store'}); setMode(data.mode,data.configuration||{}); if(!res.ok) throw new Error(data.error||`Could not read event (HTTP ${res.status}).`); appState=data.state; render(); }
  catch(err){appState=null;$('modeLabel').textContent='UNAVAILABLE';$('modeDetail').textContent='Local service did not return a valid response';$('footerMode').textContent='Start the local server or retry';render();showMessage(`Local service unavailable: ${err.message}`,true)}
}
function setMode(mode,config){
  $('modeLabel').textContent=mode+' MODE';
  $('modeDetail').textContent=mode==='AWS'?`Private Lambda · ${config.region}`:'In-memory demonstration';
  $('footerMode').textContent=mode==='AWS'?`AWS CLI · ${config.lambda} · ${config.region}`:'LOCAL · simulated participant identities';
}
async function act(action,extra={}){
  const buttons=[...document.querySelectorAll('button')]; buttons.forEach(b=>b.disabled=true);
  try{
    const {response:res,data}=await window.PursuitHttp.requestJson('/api/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,...extra})});
    if(!res.ok) throw new Error(data.error||'Command failed');
    appState=data.state; lastOutcome=data.outcome;
    const outcome=data.outcome||{};
    const status=outcome.status||'COMPLETED';
    if(['initialize','import_event','disruption','custom_disruption'].includes(action))lastSearchOutcome=null;
    if(status==='ACTIVATED')lastSearchOutcome=null;
    if(action==='proposal')lastSearchOutcome={status:outcome.search_status||status,explored:outcome.explored};
    if(status==='REJECTED')rejectedActions.push({at:Date.now()/1000,text:`${action.replaceAll('_',' ')} rejected${outcome.reason?`: ${outcome.reason}`:''}`});
    render();
    const detail=outcome.reason?` · ${outcome.reason}`:outcome.search_status?` · search ${outcome.search_status}, ${outcome.explored} states`:'';
    const error=['REJECTED','INFEASIBLE','SEARCH_EXHAUSTED'].includes(status);
    showMessage(`${status}${detail}`,error,status==='ACTIVATED'||status==='CREATED'||status==='RECORDED'||status==='APPROVED');
  }catch(err){showMessage(err.message,true); await refresh();}
  finally{buttons.forEach(b=>b.disabled=false); refreshButtons();}
}
function showMessage(text,error=false,success=false){const box=$('message');box.textContent=text;box.className='message'+(error?' error':success?' success':'');}
function timeText(min){const n=Number(min);return `${String(Math.floor(n/60)%24).padStart(2,'0')}:${String(n%60).padStart(2,'0')}`;}
function currentProposal(){if(!appState)return null;return [...appState.proposals].reverse().find(p=>p.state==='PROPOSED')||null;}
function render(){
  if(!appState){$('revisionLabel').textContent='No active event';$('planVersion').textContent='Awaiting event';$('timeline').className='timeline empty-state';$('timeline').textContent='Import an event definition or initialize the synthetic wedding.';$('proposalContent').innerHTML='';$('approvals').textContent='Approvals appear when a recovery proposal is generated.';$('history').innerHTML='<li>Waiting for an event.</li>';$('impact').textContent='Affected and preserved commitments will appear here.';$('searchOutcome').textContent='Record a disruption to start a bounded recovery search.';refreshButtons();return;}
  $('revisionLabel').textContent=`Event revision ${appState.revision}`;
  $('scenarioLabel').textContent=appState.event.name==='winter-wedding-synthetic'?'SYNTHETIC WINTER WEDDING':`${appState.event.name} · IMPORTED EVENT`;
  $('planVersion').textContent=`Accepted plan v${appState.accepted_plan.version}`;
  const plan=appState.accepted_plan.commitments; const event=appState.event;
  renderTimeline(plan,event,appState.blocked_commitments,currentProposal());
  renderDisruptionOptions(event);
  renderProposals();renderApprovals();renderImpact();renderHistory();renderSteps();refreshButtons();
}
function renderTimeline(plan,event,blocked,proposal){
  const activities=event.activities; const starts=plan.map(c=>c.start); const min=Math.min(...starts.map((t,i)=>Math.min(t,activities[i].window[0])))-10;const max=Math.max(...activities.map(a=>a.window[1]))+5;const span=max-min;
  let html='<div class="timeline-axis">';for(let t=Math.ceil(min/30)*30;t<=max;t+=30)html+=`<span style="left:${(t-min)/span*100}%">${timeText(t)}</span>`;html+='</div>';
  for(const act of activities){const c=plan.find(x=>x.commitment_id===act.name);if(!c)continue;const next=proposal?.replacement.commitments.find(x=>x.commitment_id===act.name);const changed=next&&(next.start!==c.start||next.resource!==c.resource);const left=(c.start-min)/span*100;const width=Math.max(c.duration/span*100,3);const cls=blocked.includes(act.name)?'blocked':((['STARTED','IRREVERSIBLE','COMPLETED'].includes(c.state)||act.change_prohibited)?'protected':changed?'changed':'');
    html+=`<div class="activity-row"><div class="activity-label"><strong>${escapeHtml(labels[act.name]||act.name)}</strong><small>${escapeHtml(actorNames[c.participant]||c.participant)}${c.state==='STARTED'?' · already started':''}${c.state==='IRREVERSIBLE'||act.change_prohibited?' · change-protected':''}</small></div><div class="track">${changed?`<div class="bar before" style="left:${left}%;width:${width}%" title="Accepted ${timeText(c.start)}">${timeText(c.start)} accepted</div>`:''}<div class="bar ${cls}" style="left:${((changed?next.start:c.start)-min)/span*100}%;width:${Math.max(c.duration/span*100,3)}%" title="${changed?'Proposed':'Accepted'} ${timeText(changed?next.start:c.start)}">${timeText(changed?next.start:c.start)}${changed?' proposed':''}</div>${blocked.includes(act.name)?'<span class="start-text">BLOCKED</span>':''}</div></div>`;
  }
  $('timeline').className='timeline';$('timeline').innerHTML=html;
}
function renderProposals(){
 const props=appState.proposals;const active=currentProposal();
  const searchStatuses=['OPTIMAL','FEASIBLE','INFEASIBLE','SEARCH_EXHAUSTED'];
  const searchStatus=active?(lastSearchOutcome?.status||lastOutcome?.search_status||null):(searchStatuses.includes(lastOutcome?.status)?lastOutcome.status:null);
  if(searchStatus){$('searchOutcome').className='search-outcome'+(['INFEASIBLE','SEARCH_EXHAUSTED'].includes(searchStatus)?' status-error':'');$('searchOutcome').innerHTML=`<strong>${searchStatus}</strong>${describeStatus[searchStatus]||''} - ${lastSearchOutcome?.explored??lastOutcome?.explored??0} search states`;}
  else if(active){$('searchOutcome').className='search-outcome';$('searchOutcome').innerHTML=`<strong>FEASIBLE</strong>${describeStatus.FEASIBLE} - proposal ${escapeHtml(active.proposal_id)}`;}
  else if(!props.length){$('proposalContent').innerHTML='';$('searchOutcome').innerHTML='Record a disruption, then run recovery search.';return;}
 const shown=active||[...props].reverse()[0];
 const deadline=shown.expires_at_epoch?new Date(shown.expires_at_epoch*1000).toLocaleString():'No persisted deadline';
 const workflow=shown.workflow_status||'NOT_CONFIGURED';
 const rows=shown.changes.map(ch=>{const req=shown.requirements.find(r=>r.participant===ch.participant);const approved=(appState.valid_approvals[shown.proposal_id]||[]).includes(ch.participant);return `<div class="change-row"><span class="commitment">${escapeHtml(labels[ch.commitment_id]||ch.commitment_id)}</span><span class="times">${timeText(ch.before_start)} → ${timeText(ch.after_start)}</span><span class="participant">${escapeHtml(actorNames[ch.participant]||ch.participant)}</span><span class="reason">${escapeHtml(reasonFor(ch.commitment_id,appState.event))}</span></div>`;}).join('');
 let extra='';
 for(const p of [...props].reverse())if(p.state==='SUPERSEDED')extra+=`<div class="proposal-controls"><small>${escapeHtml(p.proposal_id)} · ${p.state} · ${p.changes.length} commitment changes</small><button class="button secondary stale-button" data-pid="${escapeHtml(p.proposal_id)}">Attempt activation</button></div>`;
 $('proposalContent').innerHTML=`<div class="change-list"><div class="change-head"><span>Commitment</span><span>Accepted → proposed</span><span>Participant</span><span>Dependency reason</span></div>${rows||'<p class="section-copy">No commitment times changed in this proposal.</p>'}</div><div class="proposal-controls"><small>${escapeHtml(shown.proposal_id)} · ${shown.changes.length} changed commitments · ${shown.requirements.length} participant approvals required</small>${active?`<button class="button primary activate-button" data-pid="${escapeHtml(active.proposal_id)}">Activate replacement</button>`:''}</div>${extra}`;
  const lifecycle=document.createElement('p');lifecycle.className='section-copy';lifecycle.textContent=`Approval deadline: ${deadline}. Expiry workflow: ${workflow}.`;$('proposalContent').appendChild(lifecycle);
  document.querySelectorAll('.activate-button,.stale-button').forEach(b=>b.onclick=()=>act('activate',{proposal_id:b.dataset.pid}));
  if(!searchStatus){const message=shown.state==='ACTIVE'?'Replacement activated; these changes are now in the accepted plan.':shown.state==='SUPERSEDED'?'This proposal was replaced after a later disruption and cannot be activated.':shown.state==='REJECTED'?'This proposal was rejected.':'Candidate from the actual recovery engine with assigned participant approvals.';$('searchOutcome').className='search-outcome';$('searchOutcome').innerHTML=`<strong>${escapeHtml(shown.state)}</strong>${message}`;}
}
function reasonFor(id,event){const a=event.activities.find(x=>x.name===id);if(appState.incoming_disruptions.some(d=>d.affected_commitments.includes(id)))return 'Observed disruption';if(a.deps.length)return `Depends on ${a.deps.map(x=>labels[x]||x).join(', ')}`;return 'Recovery constraint';}
function renderApprovals(){
 const proposal=currentProposal();if(!proposal){const obsolete=[...appState.proposals].reverse().find(p=>p.state!=='PROPOSED');$('approvals').innerHTML=obsolete?`<div class="approval-item invalidated"><b>${obsolete.proposal_id} is ${obsolete.state.toLowerCase()}</b><p>Generate a current recovery proposal to see retained and reconsidered approvals.</p></div>`:'No current proposal has assigned approvals.';return;}
 const valid=appState.valid_approvals[proposal.proposal_id]||[];const reqs=proposal.requirements;
 $('approvals').innerHTML=reqs.length?reqs.map(req=>{const yes=valid.includes(req.participant);const previouslyApproved=appState.proposals.some(p=>p.proposal_id!==proposal.proposal_id&&p.state==='SUPERSEDED'&&(appState.approvals[p.proposal_id]||[]).includes(req.participant));const oldApproval=!yes&&previouslyApproved;const changeText=req.changes.map(c=>`${escapeHtml(labels[c.commitment_id]||c.commitment_id)}: ${timeText(c.before_start)} → ${timeText(c.after_start)}`).join('; ');const assumptions=req.assumptions.map(([name,version])=>`${escapeHtml(name)} v${version}`).join(' · ');const invalidation=oldApproval?invalidationReason(req,proposal):'';return `<div class="approval-item ${yes?'retained':oldApproval?'invalidated':''}"><div class="approval-top"><strong>${escapeHtml(actorNames[req.participant]||req.participant)}</strong><span class="status-pill ${yes?'valid':oldApproval?'invalid':''}">${yes?'VALID':oldApproval?'INVALIDATED': 'REQUESTED'}</span></div><p>Accept: ${changeText}</p>${invalidation?`<p class="invalid-reason">${escapeHtml(invalidation)}</p>`:''}<small>Bound to ${assumptions||'commitment versions'} · ${req.content_hash.slice(0,12)}…</small>${yes?'':`<button class="button secondary approve-button" data-pid="${escapeHtml(proposal.proposal_id)}" data-person="${escapeHtml(req.participant)}">Approve assigned changes</button>`}</div>`;}).join(''):'<div class="empty-state">No participant changes require approval.</div>';
 document.querySelectorAll('.approve-button').forEach(b=>b.onclick=()=>act('approve',{proposal_id:b.dataset.pid,participant:b.dataset.person}));
}
function invalidationReason(req,current){
 const oldProposal=appState.proposals.find(p=>p.proposal_id!==current.proposal_id&&p.state==='SUPERSEDED'&&(appState.approvals[p.proposal_id]||[]).includes(req.participant));
 const oldReq=oldProposal?.requirements.find(x=>x.participant===req.participant);if(!oldReq)return 'Prior approval was attached to the superseded proposal; this assignment now needs approval.';
 const before=new Map(oldReq.assumptions);const changed=req.assumptions.filter(([name,version])=>before.has(name)&&before.get(name)!==version);
 if(changed.length)return `Invalidated because ${changed.map(([name,v])=>`${name} changed from v${before.get(name)} to v${v}`).join(', ')}.`;
 const oldChanges=JSON.stringify(oldReq.changes);if(oldChanges!==JSON.stringify(req.changes))return 'Invalidated because the assigned commitment change differs from the prior approval.';
 return 'Prior approval was bound to the superseded proposal content and cannot be reused.';
}
function renderImpact(){
 const impacts=new Set(appState.incoming_disruptions.flatMap(d=>d.affected_commitments));const proposal=currentProposal();const changed=new Set(proposal?.changes.map(c=>c.commitment_id)||[]);const blocked=new Set(appState.blocked_commitments);const all=appState.accepted_plan.commitments.map(c=>c.commitment_id);const untouched=all.filter(x=>!impacts.has(x)&&!changed.has(x));
 const chips=(items,cls='')=>items.length?items.map(x=>`<span class="impact-chip ${cls}">${escapeHtml(labels[x]||x)}</span>`).join(''):'<span class="empty-state">None</span>';
 $('impact').innerHTML=`<div class="impact-group"><h4>Disrupted / dependency neighborhood</h4>${chips([...impacts],'changed')}</div><div class="impact-group"><h4>Blocked from execution pending recovery</h4>${chips([...blocked],'blocked')}</div><div class="impact-group"><h4>Unaffected accepted arrangements</h4>${chips(untouched)}</div>`;
}
function renderHistory(){
 const items=appState.history||[];const disruptions=appState.incoming_disruptions||[];let entries=[];let disruptionIndex=0;let proposalIndex=0;
 for(const h of items){let text=`${h.type.replaceAll('_',' ')} · ${h.outcome}`;if(h.type==='record_disruption'&&disruptions[disruptionIndex]){const d=disruptions[disruptionIndex++];text=`Observed ${d.assumption} change · affected ${d.affected_commitments.map(x=>labels[x]||x).join(', ')}`;}else if(h.type==='generate_proposal'&&appState.proposals[proposalIndex]){const p=appState.proposals[proposalIndex++];text=`${escapeHtml(p.proposal_id)} proposed · ${p.changes.length} commitment changes`;}entries.push({at:h.at||0,text});}
 entries.push(...rejectedActions);entries.sort((a,b)=>a.at-b.at);
 $('history').innerHTML=entries.length?entries.map(e=>`<li>${escapeHtml(e.text)}</li>`).join(''):'<li>Waiting for a disruption.</li>';
}
function renderDisruptionOptions(event){
 const activitySelect=$('activityTarget'),resourceSelect=$('resourceTarget');
 const oldActivity=activitySelect.value,oldResource=resourceSelect.value;
 activitySelect.innerHTML=event.activities.map(a=>`<option value="${escapeHtml(a.name)}">${escapeHtml(labels[a.name]||a.name)} (${escapeHtml(actorNames[appState.participants?.[a.name]]||appState.participants?.[a.name]||a.name)})</option>`).join('');
 const resources=[...new Set(event.resource_windows.map(row=>row[0]))];
 resourceSelect.innerHTML=resources.map(r=>`<option value="${escapeHtml(r)}">${escapeHtml(r)}</option>`).join('');
 if([...activitySelect.options].some(o=>o.value===oldActivity))activitySelect.value=oldActivity;
 if([...resourceSelect.options].some(o=>o.value===oldResource))resourceSelect.value=oldResource;
 const customKind=$('customKind').value;const isResource=customKind==='resource_window';const isWindow=customKind!=='observed_start';
 $('activityTargetWrap').classList.toggle('hidden',isResource);
 $('resourceTargetWrap').classList.toggle('hidden',!isResource);
 $('endWrap').classList.toggle('hidden',!isWindow);
}
function renderSteps(){
 const disruptions=appState.incoming_disruptions.length;const proposals=appState.proposals;const current=currentProposal();const activated=proposals.some(p=>p.state==='ACTIVE');const step=activated?5:current?( (appState.valid_approvals[current.proposal_id]||[]).length===current.requirements.length?4:3):disruptions?2:1;
 document.querySelectorAll('.steps span').forEach(s=>{const n=Number(s.dataset.step);s.classList.toggle('active',n===step);s.classList.toggle('done',n<step);});
}
function refreshButtons(){const ready=!!appState;const names=ready?appState.event.activities.map(a=>a.name):[];const resources=ready?appState.event.resource_windows.map(r=>r[0]):[];const wedding=names.includes('arrival')&&names.includes('photos')&&names.includes('ceremony')&&resources.includes('photographer');$('initBtn').disabled=ready;$('initBtn').textContent=ready?'Event loaded':'Initialize wedding';$('proposalBtn').disabled=!ready||!appState.incoming_disruptions.length||!appState.blocked_commitments.length||!!currentProposal();$('shuttleBtn').disabled=!wedding||appState.incoming_disruptions.some(d=>d.disruption_id==='shuttle-late');$('photoBtn').disabled=!wedding||!appState.incoming_disruptions.some(d=>d.disruption_id==='shuttle-late')||appState.incoming_disruptions.some(d=>d.disruption_id==='photographer-departure');$('customDisruptionBtn').disabled=!ready;}
async function compare(){
 $('compareBtn').disabled=true;$('comparison').textContent='Calculating from the fair in-memory recovery baseline…';
 try{const {response:res,data}=await window.PursuitHttp.requestJson('/api/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'compare',count:20})});if(!res.ok)throw new Error(data.error||`Comparison failed (HTTP ${res.status}).`);const rows=data.outcome.results;
  const keys=[['initial_requests','Initial approval requests'],['additional_requests','Additional requests'],['total_requests','Total requests'],['retained','Approvals retained'],['unaffected_commitments_modified','Unaffected commitments modified'],['hard_constraint_violations','Constraint violations']];
  const sensitivityRows=data.outcome.sensitivity.map(item=>{const whole=item.results.whole,scoped=item.results.participant;return `<tr><td>${item.affected} of 20</td><td>${whole.additional_approval_requests}</td><td>${scoped.additional_approval_requests}</td><td>${whole.approvals_retained}</td><td>${scoped.approvals_retained}</td><td>${escapeHtml(whole.activation)} / ${escapeHtml(scoped.activation)}</td></tr>`;}).join('');
  $('comparison').innerHTML=`<table class="compare-table"><thead><tr><th>Policy</th>${keys.map(x=>`<th>${x[1]}</th>`).join('')}<th>Activation</th></tr></thead><tbody>${['whole','participant'].map(k=>`<tr><td>${k==='whole'?'Whole plan':'Dependency scoped'}</td>${keys.map(([key])=>`<td class="${key==='additional_requests'&&k==='participant'?'good':''}">${rows[k][key]}</td>`).join('')}<td>${escapeHtml(rows[k].activation)}</td></tr>`).join('')}</tbody></table><p class="section-copy">20 synthetic participants ? equal initial authorization scope ? calculated from the in-memory approval policies. Not a real event performance claim.</p><h4>Second disruption sensitivity</h4><table class="compare-table"><thead><tr><th>Initially approved participants affected</th><th>Whole plan asks again</th><th>Pursuit asks again</th><th>Whole retained</th><th>Pursuit retained</th><th>Activation: whole / Pursuit</th></tr></thead><tbody>${sensitivityRows}</tbody></table>`;
  const contentRows=data.outcome.sensitivity.map(item=>{const policy=item.results.commitment;return `<tr><td>${item.affected} of 20</td><td>${policy.additional_approval_requests}</td><td>${policy.approvals_retained}</td><td>${policy.retained_with_stale_bound_assumptions}</td><td>${escapeHtml(policy.activation)}</td></tr>`;}).join('');
  $('comparison').insertAdjacentHTML('beforeend',`<h4>Commitment-content-only challenger</h4><p class="section-copy">Same participant set, changes and constraints. It binds proposed commitment content but omits supporting assumptions.</p><table class="compare-table"><thead><tr><th>Initially affected</th><th>Additional requests</th><th>Approvals retained</th><th>Retained with changed assumption</th><th>Activation</th></tr></thead><tbody>${contentRows}</tbody></table>`);
 }catch(err){$('comparison').textContent=`Comparison failed: ${err.message}`;}finally{$('compareBtn').disabled=false;}
}
$('initBtn').onclick=()=>act('initialize');$('proposalBtn').onclick=()=>act('proposal');
$('shuttleBtn').onclick=()=>act('disruption',{kind:'shuttle_delay',arrival:Number($('arrivalTime').value)});
$('photoBtn').onclick=()=>act('disruption',{kind:'photographer_departure',deadline:Number($('photoDeadline').value)});
$('compareBtn').onclick=compare;
$('customKind').onchange=()=>appState&&renderDisruptionOptions(appState.event);
$('customDisruptionBtn').onclick=()=>{const kind=$('customKind').value;const payload={action:'custom_disruption',kind};if(kind==='observed_start'){payload.activity=$('activityTarget').value;payload.actual_start=Number($('customStart').value);}else if(kind==='activity_window'){payload.activity=$('activityTarget').value;payload.start=Number($('customStart').value);payload.end=Number($('customEnd').value);}else{payload.resource=$('resourceTarget').value;payload.start=Number($('customStart').value);payload.end=Number($('customEnd').value);}act(payload.action,payload);};
$('importBtn').onclick=()=>{try{const definition=JSON.parse($('eventJson').value);act('import_event',{definition,event_id:$('importId').value||undefined});}catch(err){showMessage(`Invalid JSON: ${err.message}`,true);}};
refresh();
