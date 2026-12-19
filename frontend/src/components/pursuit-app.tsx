"use client";

import * as React from "react";
import Script from "next/script";
import Link from "next/link";
import { ArrowRight, CalendarDays, LogOut, Settings2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { BranchingReasoningChatInput } from "@/components/ui/branching-reasoning-chat-input";
import { api, clock, label, PursuitApiError } from "@/lib/api";
import { beginAuth, clearInvitation, finishAuth, invitationFromUrl, setStoredEvent, signOut, storedEvent } from "@/lib/auth";
import type { Activity, Disruption, EventSetupWizard, EventState, Proposal, Role } from "@/lib/contracts";

type Line = { id: string; kind: "incoming" | "outgoing" | "state" | "system"; title?: string; body?: string; action?: React.ReactNode; approvalStates?: { participant: string; approved: boolean }[]; active?: boolean };

export function PursuitApp({ role }: { role: Role }) {
  const [token,setToken]=React.useState(""); const [expires,setExpires]=React.useState(0); const [eventId,setEventId]=React.useState(""); const [account,setAccount]=React.useState("");
  const [forbiddenEvent,setForbiddenEvent]=React.useState(""); const [reportsForbiddenEvent,setReportsForbiddenEvent]=React.useState("");
  const reportsRequest=React.useRef("");
  const [state,setState]=React.useState<EventState|null>(null); const [loading,setLoading]=React.useState(false); const [error,setError]=React.useState("");
  const [message,setMessage]=React.useState(""); const [draft,setDraft]=React.useState<{ message:string; revision:number; disruption:Disruption; target?:string; certainty?:string }|null>(null);
  const [scheduleOpen,setScheduleOpen]=React.useState(false); const [settingsOpen,setSettingsOpen]=React.useState(false); const [settingsTop,setSettingsTop]=React.useState(80); const headerRef=React.useRef<HTMLElement|null>(null); const [invites,setInvites]=React.useState<Record<string,string>>({});
  const [eventCode,setEventCode]=React.useState(""); const [createRequested,setCreateRequested]=React.useState(false);
  const [memberSubject,setMemberSubject]=React.useState(""); const [memberLabel,setMemberLabel]=React.useState(""); const [memberPhone,setMemberPhone]=React.useState("");
  const [wizard,setWizard]=React.useState<EventSetupWizard|null>(null); const [wizardReady,setWizardReady]=React.useState(false);
  const [review,setReview]=React.useState<{name:string;activities:Activity[];participants:Record<string,string>;resource_windows:[string,number,number][]}|null>(null);
  const [editIndex,setEditIndex]=React.useState<number|null>(null);
  const [dialog,setDialog]=React.useState<{id:string;from:"user"|"pursuit";text:string}[]>([]);
  const [busy,setBusy]=React.useState(false); const [feedback,setFeedback]=React.useState("");
  const isCoordinator=role==="coordinator";
  const callback=React.useCallback(async (access:string,eid:string)=>{
    setToken(access); setEventId(eid);
    if(eid){setStoredEvent(role,eid); await load(access,eid);}
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[role]);

  async function load(access=token,eid=eventId,silent=false){
    if(!access||!eid||forbiddenEvent===eid)return null;
    if(!silent)setLoading(true); setError("");
    try{
      const next=await api.read(eid,access);setState(next);setEventId(eid);setStoredEvent(role,eid);
      if(isCoordinator&&reportsForbiddenEvent!==eid&&reportsRequest.current!==eid){
        reportsRequest.current=eid;
        try{const reports=await api.reports(eid,access);setState({...next,whatsapp_drafts:reports.drafts});}
        catch(reason){if(reason instanceof PursuitApiError&&reason.status===403){setReportsForbiddenEvent(eid);setError("");}else if(!silent)setError("Incoming reports could not be checked. The event schedule is still available.");}
        finally{if(reportsRequest.current===eid)reportsRequest.current="";}
      }
      return next;
    }catch(reason){
      if(reason instanceof PursuitApiError&&reason.status===403){setForbiddenEvent(eid);setError("");}
      else setError(reason instanceof Error?reason.message:"Pursuit could not load this event.");
      if(!silent)setState(null);return null;
    }
    finally{if(!silent)setLoading(false);}
  }

  React.useEffect(()=>{
    const eventParam=new URLSearchParams(location.search).get("event")||"";
    const invite=invitationFromUrl(); if(invite)sessionStorage.setItem("pursuit.invite.token",invite);
    if(eventParam)sessionStorage.setItem(`pursuit.${role}.event`,eventParam);
    const event=eventParam||storedEvent(role);
    finishAuth(role).then(async result=>{
      if(event)setEventCode(event);
      if(!result)return;
      const pending=sessionStorage.getItem("pursuit.invite.token");
      if(role==="participant"&&pending&&event){
        setToken(result.accessToken);setExpires(result.expiresAt);setEventId(event);
        try{await api.acceptInvite(event,pending,result.accessToken);clearInvitation();}
        catch(reason){clearInvitation();setError(reason instanceof Error?reason.message:"This invitation could not be accepted. Ask for a new link.");return;}
      }
      setExpires(result.expiresAt);setAccount(result.account);await callback(result.accessToken,event);
    }).catch(reason=>setError(reason instanceof Error?reason.message:"Sign-in could not be completed."));
  },[callback,role]);

  React.useEffect(()=>{if(!token||!expires)return;const timer=window.setTimeout(()=>{setToken("");setAccount("");setState(null);setError("Your sign-in session expired. Sign in again to continue.");},Math.max(0,expires-Date.now()));return()=>window.clearTimeout(timer);},[token,expires]);
  // Polling is tied to the active identity and event; drafts remain in component state.
  React.useEffect(()=>{
    if(!token||!eventId||forbiddenEvent===eventId)return;
    const poll=()=>{if(!document.hidden)void load(token,eventId,true);};
    const timer=window.setInterval(poll,15000);
    const visible=()=>{if(!document.hidden)poll();};document.addEventListener("visibilitychange",visible);
    return()=>{if(timer)clearInterval(timer);document.removeEventListener("visibilitychange",visible);};
  // Keep draft text and confirmation independent from refreshed state.
  },[token,eventId,forbiddenEvent,reportsForbiddenEvent]); // eslint-disable-line react-hooks/exhaustive-deps

  // The staged event setup module initializes after it loads.
  /* eslint-disable react-hooks/set-state-in-effect */
  React.useEffect(()=>{if(isCoordinator&&token&&!eventId&&createRequested&&wizardReady&&!wizard){
    const factory=window.PursuitEventSetup?.createEventSetup;
    if(factory){setWizard(factory(async(payload)=>{const value=payload as {event:unknown;participants:Record<string,string>};setBusy(true);try{const created=await api.create(value.event,value.participants,token);setEventId(created.event_id);setStoredEvent(role,created.event_id);setReview(null);setWizard(null);setFeedback("Event created.");await load(token,created.event_id);}catch(reason){setError(reason instanceof Error?reason.message:"Event was not created.");}finally{setBusy(false);}}));setDialog([{id:crypto.randomUUID(),from:"pursuit",text:"What should we call your event?"}]);}
  }},[isCoordinator,token,eventId,createRequested,wizardReady,wizard,role]); // eslint-disable-line react-hooks/exhaustive-deps
  /* eslint-enable react-hooks/set-state-in-effect */

  const activeProposal=React.useMemo(()=>[...(state?.proposals||[])].reverse().find(p=>p.state==="PROPOSED"),[state]);
  const historyProposal=React.useMemo(()=>[...(state?.proposals||[])].reverse().find(p=>["ACTIVE","ACTIVATED"].includes(p.state)),[state]);
  const required=activeProposal?.requirements||[];const valid=new Set(activeProposal?state?.valid_approvals?.[activeProposal.proposal_id]||[]:[]);
  const ready=!!activeProposal&&activeProposal.state==="PROPOSED"&&required.every(r=>valid.has(r.participant));
  const lines:Line[]=React.useMemo(()=>{
    const result:Line[]=[];
    if(!token){result.push({id:"intro",kind:"state",title:isCoordinator?"Coordinate an event":"Join an event",body:isCoordinator?"Sign in or create an account. You can create your own event after signing in.":"Open an invitation from your coordinator, then sign in to see only the commitments assigned to you."});return result;}
    if(review){result.push({id:"review",kind:"state",title:review.name,body:"Check each commitment before creating the event. The times below are the details you entered."});return result;}
    if(!state){result.push({id:"empty",kind:"state",title:eventId?"Event not open":"Open an event",body:isCoordinator?"Enter an event code to reopen an event you coordinate, or start a new one.":"Enter an event code from your coordinator, or open your invitation link. Event access is checked securely."});return result;}
    const commitments=state.accepted_plan?.commitments||[];
    if(commitments.length)result.push({id:"accepted",kind:"state",title:"Current schedule",body:commitments.slice().sort((a,b)=>a.start-b.start).map(item=>`${clock(item.start)}  ${label(item.commitment_id)}${item.participant?` · ${label(item.participant)}`:""}`).join("\n")});
    for(const disruption of state.incoming_disruptions||[]){
      if(!isCoordinator&&!((state.event.activities||[]).some(a=>a.name===disruption.commitment_id)))continue;
      const detail=disruption.actual_start!=null?`${label(disruption.commitment_id||"Commitment")} actually started at ${clock(disruption.actual_start)}.`:(disruption.window_updates||[]).map(([name,start,end])=>`${label(name)} availability changed to ${clock(start)}–${clock(end)}.`).join(" ")||(disruption.resource_windows||[]).map(([name,start,end])=>`${label(name)} is available ${clock(start)}–${clock(end)}.`).join(" ");
      result.push({id:`disruption-${disruption.assumption}-${disruption.version}`,kind:"state",title:"Observed change",body:detail||"An event condition changed."});
    }
    if(isCoordinator)for(const report of state.whatsapp_drafts||[])if(report.status==="PENDING")result.push({id:`report-${report.draft_id}`,kind:"state",title:"Incoming vendor report",body:`${report.message||"A participant sent a report."}\n${report.participant||"Event participant"}`,action:<div className="action-row"><Button onClick={()=>void run(async()=>{await api.confirmReport(eventId,report.draft_id,token);await load();})}>Review and record</Button><Button variant="secondary" onClick={()=>void run(async()=>{await api.rejectReport(eventId,report.draft_id,token);await load();})}>Dismiss report</Button></div>});
    if(activeProposal){
      const proposal=activeProposal;const changes=proposal.changes||[];const proposalRequirements=proposal.requirements||[];
      let body=changes.length?changes.map(c=>`${label(c.commitment_id)}: ${clock(c.before_start)} → ${clock(c.after_start)}`).join("\n"):"The search did not produce a changed schedule.";
      if(proposal.search_status==="INFEASIBLE")body="No workable replacement was found. The current accepted schedule remains in place.";
      else if(proposal.search_status==="SEARCH_EXHAUSTED")body="The search reached its limit before it could finish. Pursuit cannot yet say whether a workable replacement exists.";
      const approvalStates=required.map(req=>({participant:req.participant,approved:valid.has(req.participant)}));
      const ownRequirement=proposalRequirements[0];
      result.push({id:`proposal-${proposal.proposal_id}`,kind:"state",title:proposal.search_status==="INFEASIBLE"?"No safe replacement found":"Proposed replacement",body,approvalStates,action:<div className="action-row">{isCoordinator&&!ready&&required.length>0&&<span className="message-meta">Waiting for {required.filter(r=>!valid.has(r.participant)).map(r=>label(r.participant)).join(" and ")} to respond.</span>}{isCoordinator&&ready&&<Button disabled={busy} onClick={()=>void run(async()=>{await api.activate(eventId,proposal.proposal_id,token);setFeedback("The replacement is active.");await load();})}>Activate this schedule</Button>}{!isCoordinator&&ownRequirement&&!valid.has(ownRequirement.participant)&&<><Button disabled={busy} onClick={()=>void decide(proposal,"APPROVE")}>Yes, I can</Button><Button variant="secondary" disabled={busy} onClick={()=>void decide(proposal,"REJECT")}>Unable to make it</Button></>}</div>});
    }
    if(historyProposal&&!activeProposal)result.push({id:`active-${historyProposal.proposal_id}`,kind:"state",title:"This schedule is active",active:true,body:(historyProposal.changes||[]).map(c=>{const current=commitments.find(x=>x.commitment_id===c.commitment_id);return `${label(c.commitment_id)} is now scheduled at ${clock(current?.start??c.after_start)}.`;}).join("\n")||"The updated schedule is now in effect."});
    const unresolvedDisruption=(state.blocked_commitments||[]).length>0;
    if(!activeProposal&&isCoordinator&&unresolvedDisruption){result.push({id:"generate",kind:"state",title:"Check the updated conditions",body:"Pursuit can look for a replacement schedule. The accepted plan stays in place until participants agree and you activate it.",action:<div className="action-row"><Button disabled={busy} onClick={()=>void run(async()=>{const outcome=await api.propose(eventId,token);setFeedback(outcome.status==="INFEASIBLE"?"No workable replacement was found. The accepted schedule remains in place.":outcome.status==="SEARCH_EXHAUSTED"?"The search ended before finding a complete answer. The accepted schedule remains in place.":outcome.search_status==="SEARCH_EXHAUSTED"?"A replacement was found, but the search ended before it could finish. No optimality claim is made.":"A replacement is ready for participant review.");await load();})}>Find a workable schedule</Button></div>});}
    if(!isCoordinator&&activeProposal?.state==="PROPOSED"&&required.length===0)result.push({id:"none",kind:"state",title:"No decision is open for you",body:"This proposed change does not include a commitment assigned to you."});
    return result;
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[token,state,review,activeProposal,historyProposal,isCoordinator,eventId,busy]);

  function toggleSettings(){if(!settingsOpen)setSettingsTop((headerRef.current?.offsetHeight||72)+8);setSettingsOpen(open=>!open);}
  React.useEffect(()=>{if(!settingsOpen)return;const resize=()=>setSettingsTop((headerRef.current?.offsetHeight||72)+8);window.addEventListener("resize",resize);return()=>window.removeEventListener("resize",resize);},[settingsOpen]);
  async function run(task:()=>Promise<unknown>){setBusy(true);setError("");try{await task();}catch(reason){setError(reason instanceof Error?reason.message:"That action could not be completed.");}finally{setBusy(false);}}
  async function decide(proposal:Proposal,decision:"APPROVE"|"REJECT"){await run(async()=>{await api.decide(eventId,proposal.proposal_id,decision,token);setFeedback(decision==="APPROVE"?"Your approval was recorded.":"Your decision was recorded.");await load();});}

  async function sendText(text:string){
    setMessage(text);setError("");setDialog(previous=>[...previous,{id:crypto.randomUUID(),from:"user",text}]);
    if(!token){return;}
    if(wizard){const response=wizard.submit(text);const isReview=response.kind==="review";const reply=isReview?"Review the event details before creating it.":response.text;setDialog(previous=>[...previous,{id:crypto.randomUUID(),from:"pursuit",text:reply}]);if(isReview)setReview(response);return;}
    if(!state){setError("Join an event invitation before sending a report.");return;}
    await run(async()=>{const result=await api.preview(eventId,text,token);if(result.decision!=="DRAFT"||!result.disruption){const reply=result.reason||"Please add more detail so Pursuit can identify the change.";setDraft(null);setDialog(previous=>[...previous,{id:crypto.randomUUID(),from:"pursuit",text:reply}]);return;}setDraft({message:text,revision:result.based_on_revision??state.revision,disruption:result.disruption,target:result.target,certainty:result.certainty});const reply=result.certainty==="ESTIMATE"?"This sounds like an estimate. Nothing has changed; report the observed time when it is known.":`Please review: ${describeDisruption(result.disruption,result.target)} Nothing is recorded until you confirm.`;setDialog(previous=>[...previous,{id:crypto.randomUUID(),from:"pursuit",text:reply}]);});
  }
  function describeDisruption(change:Disruption,target?:string){if(change.actual_start!=null)return `${target||label(change.commitment_id||"")} actually started at ${clock(change.actual_start)}.`;if(change.window_updates?.length)return change.window_updates.map(([name,start,end])=>`${label(name)} is now available from ${clock(start)} to ${clock(end)}.`).join(" ");return "The reported availability changed.";}
  async function confirmDraft(){if(!draft||!state)return;await run(async()=>{const latest=await api.read(eventId,token);if(latest.revision!==draft.revision){setState(latest);setDraft(null);throw new Error("The event changed while you were reviewing this report. Read the current plan and send it again.");}if(isCoordinator)await api.record(eventId,draft.disruption,draft.revision,token);else await api.sendReport(eventId,draft.message,draft.revision,token);setDraft(null);setMessage("");setFeedback(isCoordinator?"The observed change was recorded.":"Your report was sent to the coordinator.");await load();});}
  async function createInvite(person:string){await run(async()=>{const result=await api.invite(eventId,person,token);setInvites(prev=>({...prev,[person]:result.invitation_url}));});}
  async function openEvent(code=eventCode){const candidate=code.trim();if(!/^[A-Za-z0-9_-]{1,80}$/.test(candidate)){setError("Enter a valid event code.");return;}setForbiddenEvent("");setReportsForbiddenEvent("");setEventCode(candidate);await load(token,candidate);}
  async function assignMember(){if(!memberSubject.trim()||!memberLabel){setError("Enter the participant's verified subject and assigned label.");return;}await run(async()=>{await api.assignMember(eventId,memberSubject.trim(),memberLabel,memberPhone.trim(),token);setFeedback("Participant access was updated.");setMemberSubject("");await load();});}
  async function copyInvite(url:string){try{await navigator.clipboard.writeText(url);setFeedback("Invitation link copied.");}catch{setError("Copy was blocked by this browser. Open the link menu and copy it manually.");}}
  async function createEvent(){if(!review||!wizard)return;await run(async()=>{wizard.confirm();});}

  const commitments=state?.accepted_plan?.commitments||[];
  const title=state?.event?.name||review?.name||(wizard?"New event":eventId?"Open event":isCoordinator?"Your events":"Your invitation");
  const memberOptions=[...new Set(Object.values(state?.participants||{}))].filter(Boolean);
  return <main className="workspace">
    <Script src="/js/event_setup.js" strategy="afterInteractive" onLoad={()=>setWizardReady(true)} />
    <aside className="event-rail"><Link className="wordmark" href="/">Pursuit</Link><p className="rail-label">EVENT</p><div className="rail-event">{title}</div><div className="rail-bottom">{role==="coordinator"?"Coordinator":"Participant"} view<br/>Decisions stay with each person.</div></aside>
    <section className="conversation-main">
      <header ref={headerRef} className="conversation-header"><Link className="mobile-wordmark" href="/">Pursuit</Link><div className="header-title"><h1 className="event-title">{title}</h1><p className="event-role">{isCoordinator?"Coordinator":"Participant"} · {state?"Event conversation":"Secure event access"}</p>{token&&account&&<p className="account-identity" title={account} aria-label={`Signed in as ${account}`}>Signed in as {account}</p>}</div><div className="header-actions">{token&&<button className="icon-button" aria-label="Settings" aria-expanded={settingsOpen} onClick={toggleSettings}><Settings2 size={19}/></button>}{state&&<button className="icon-button schedule-toggle-mobile" aria-label="Open schedule" onClick={()=>setScheduleOpen(x=>!x)}><CalendarDays size={19}/></button>}{token&&<button className="switch-account" title="Switch account" aria-label="Switch account" onClick={()=>signOut(role)}><LogOut size={18}/><span>Switch account</span></button>}</div></header>
      {settingsOpen&&token&&<section className="settings-panel" style={{top:settingsTop}} aria-label="Event settings"><div className="settings-head"><h2>Event settings</h2><button className="icon-button" aria-label="Close settings" onClick={()=>setSettingsOpen(false)}><X size={18}/></button></div><form className="settings-form" onSubmit={event=>{event.preventDefault();void openEvent();}}><label htmlFor="settings-event-code">Open another event</label><div className="settings-open-row"><input id="settings-event-code" value={eventCode} onChange={event=>setEventCode(event.target.value)} maxLength={80} autoComplete="off" placeholder="Event code"/><Button type="submit" disabled={!token||busy}>Open</Button></div></form>{isCoordinator&&<div className="settings-section"><Button variant="secondary" disabled={busy} onClick={()=>{setSettingsOpen(false);setEventId("");setState(null);setReview(null);setWizard(null);setCreateRequested(true);}}>Start a new event</Button></div>}{isCoordinator&&state&&<details className="settings-section"><summary>Advanced membership controls</summary><p className="message-meta">Grant a verified Cognito account access to one event commitment. Event access remains enforced by the API.</p><label htmlFor="member-subject">Verified participant subject</label><input id="member-subject" value={memberSubject} onChange={event=>setMemberSubject(event.target.value)} autoComplete="off"/><label htmlFor="member-label">Assigned participant</label><select id="member-label" value={memberLabel} onChange={event=>setMemberLabel(event.target.value)}><option value="">Choose participant</option>{memberOptions.map(person=><option key={person} value={person}>{label(person)}</option>)}</select><label htmlFor="member-phone">WhatsApp number (optional)</label><input id="member-phone" value={memberPhone} onChange={event=>setMemberPhone(event.target.value)} inputMode="tel" placeholder="+15555550123"/><Button disabled={busy||!memberSubject.trim()||!memberLabel} onClick={()=>void assignMember()}>Grant event access</Button></details>}</section>}
      <div className={`conversation-body${scheduleOpen?" schedule-open":""}`}>
        <section className="thread" aria-label="Event conversation" aria-live="polite">
          {token&&isCoordinator&&reportsForbiddenEvent===eventId&&<div className="message-row"><article className="message system" role="alert"><p>This account does not have permission to view coordinator reports for this event. Event access remains unchanged. Switch account or ask the event coordinator to review access.</p></article></div>}
          {token&&forbiddenEvent===eventId&&<div className="message-row"><article className="message system" role="alert"><p>This account does not have permission to open this event. Switch account or ask the event coordinator to review access.</p></article></div>}
          {!token&&<div className="message-row"><article className="message system"><h2 className="message-title">{isCoordinator?"Coordinate an event":"Join an event"}</h2><p>{isCoordinator?"Sign in to open your event, or create an account to start one.":"Use the secure invitation link from your coordinator. Your assigned commitments appear here after you join."}</p><div className="auth-choices"><Button onClick={()=>void beginAuth(role,false).catch(e=>setError(e.message))}>Sign in <ArrowRight size={18}/></Button><Button variant="secondary" onClick={()=>void beginAuth(role,true).catch(e=>setError(e.message))}>Create account</Button></div></article></div>}
          {dialog.map(item=><div className={`message-row ${item.from==="user"?"outgoing":""}`} key={item.id}><article className="message"><p>{item.text}</p></article></div>)}
          {token&&wizard&&!review&&wizard.step==="more"&&<div className="message-row"><div className="review-choices"><Button variant="secondary" onClick={()=>void sendText("yes")}>Add another commitment</Button><Button variant="secondary" onClick={()=>{const response=wizard.submit("no");if(response.kind==="review"){const reply="Review the event details before creating it.";setDialog(previous=>[...previous,{id:crypto.randomUUID(),from:"user",text:"Review event"},{id:crypto.randomUUID(),from:"pursuit",text:reply}]);setReview(response);}}}>Review event</Button></div></div>}
          {review&&<div className="message-row"><article className="message system event-review"><h2 className="message-title">Review the event before creating it</h2><p className="message-meta">Times and responsibilities come from your answers. Participants have not agreed yet.</p>{review.activities.map((activity,index)=><div className="review-row" key={`${activity.name}-${index}`}><div><strong>{activity.name}</strong><p className="message-meta">{label(review.participants[activity.name])} · {clock(activity.start)} · {activity.duration} min</p><p className="message-meta">Available {clock(activity.window[0])}–{clock(activity.window[1])}{activity.change_prohibited?" · fixed":""}{activity.deps?.length?` · after ${activity.deps.map(label).join(", ")}`:""}</p>{editIndex===index&&<form className="edit-form" onSubmit={event=>{event.preventDefault();const form=new FormData(event.currentTarget);const parse=(key:string)=>{const raw=String(form.get(key)||"00:00");const [hours,minutes]=raw.split(":").map(Number);return hours*60+minutes;};try{const updated=wizard?.updateActivity(index,{name:String(form.get("name")),participant:String(form.get("person")),start:parse("start"),duration:Number(form.get("duration")),window:[parse("earliest"),parse("latest")],deps:String(form.get("deps")||"").split(",").map(x=>x.trim()).filter(Boolean),resources:String(form.get("resources")||"").split(",").map(x=>x.trim()).filter(Boolean),change_prohibited:form.get("fixed")==="on"});if(updated&&typeof updated==="object"&&"activities" in updated){setReview(updated as typeof review);setEditIndex(null);setError("");}}catch(reason){setError(reason instanceof Error?reason.message:"This commitment could not be updated.");}}}><label>Commitment<input name="name" defaultValue={activity.name} required maxLength={100}/></label><label>Person or vendor<input name="person" defaultValue={review.participants[activity.name]} required maxLength={100}/></label><label>Start<input name="start" type="time" defaultValue={`${String(Math.floor(activity.start/60)).padStart(2,"0")}:${String(activity.start%60).padStart(2,"0")}`} required/></label><label>Duration in minutes<input name="duration" type="number" min="1" max="720" defaultValue={activity.duration} required/></label><label>Earliest start<input name="earliest" type="time" defaultValue={`${String(Math.floor(activity.window[0]/60)).padStart(2,"0")}:${String(activity.window[0]%60).padStart(2,"0")}`} required/></label><label>Latest finish<input name="latest" type="time" defaultValue={`${String(Math.floor(activity.window[1]/60)).padStart(2,"0")}:${String(activity.window[1]%60).padStart(2,"0")}`} required/></label><label>Must follow<input name="deps" defaultValue={(activity.deps||[]).join(", ")} placeholder="Earlier commitment names"/></label><label>Shared resources<input name="resources" defaultValue={(activity.resources||[]).join(", ")} placeholder="Room or vehicle names"/></label><label className="check-field"><input name="fixed" type="checkbox" defaultChecked={activity.change_prohibited}/> Keep this commitment fixed</label><div className="action-row"><Button type="submit">Save details</Button><Button type="button" variant="secondary" onClick={()=>setEditIndex(null)}>Cancel</Button></div></form>}</div><button className="quiet-link" onClick={()=>setEditIndex(editIndex===index?null:index)}>Edit details</button></div>)}<div className="action-row"><Button disabled={busy} onClick={()=>void createEvent()}>Create event</Button><Button variant="secondary" onClick={()=>{setReview(null);setDialog(previous=>[...previous,{id:crypto.randomUUID(),from:"pursuit",text:"Continue describing a commitment to adjust the event."}]);}}>Keep editing</Button></div></article></div>}
          {token&&!state&&!review&&<div className="message-row"><article className="message system"><h2 className="message-title">{eventId?"Open another event":"Open your event"}</h2><p>{isCoordinator?"Enter the event code you already use. Or start a new event from Settings.":"Enter the event code shared by your coordinator. Pursuit checks your membership before showing event details."}</p><form className="open-event-form" onSubmit={event=>{event.preventDefault();void openEvent();}}><label htmlFor="event-code">Event code</label><div className="settings-open-row"><input id="event-code" value={eventCode} onChange={event=>setEventCode(event.target.value)} maxLength={80} autoComplete="off" placeholder="Event code"/><Button type="submit" disabled={loading||busy}>Open event</Button></div></form>{isCoordinator&&!eventId&&<div className="action-row"><Button variant="secondary" onClick={()=>setCreateRequested(true)}>Create a new event</Button></div>}</article></div>}
          {token&&state&&lines.map(line=><div key={line.id} className={`message-row ${line.kind==="incoming"?"outgoing":""}`}><article className={`message ${line.kind==="state"?"system":""} ${line.active?"active-state":""}`}>{line.title&&<h2 className="message-title">{line.title}</h2>}{line.body&&<p>{line.body}</p>}{line.approvalStates?.map(item=><p key={item.participant} className={`approval-status ${item.approved?"retained":"renewal"}`}>{item.approved?"Approval still valid":"Approval needs renewal"} · {label(item.participant)}</p>)}{line.action}</article></div>)}
          {draft&&<div className="message-row"><article className="message system"><h2 className="message-title">Check this report</h2><p>{draft.message}</p><p>{draft.certainty==="ESTIMATE"?"Estimate only. It has not been added to event state.":describeDisruption(draft.disruption,draft.target)}</p>{draft.certainty!=="ESTIMATE"&&<div className="action-row"><Button disabled={busy} onClick={()=>void confirmDraft()}>{isCoordinator?"Confirm observed change":"Send to coordinator"}</Button><Button variant="secondary" onClick={()=>setDraft(null)}>Edit message</Button></div>}</article></div>}
          {loading&&<div className="message-row"><article className="message system"><p>Loading the latest event state…</p></article></div>}
          {(feedback||error)&&<div className="message-row"><article className="message system"><p role={error?"alert":"status"}>{error||feedback}</p></article></div>}
          {token&&state&&isCoordinator&&<div className="message-row"><article className="message system"><details><summary>Invite participants</summary><p>Each link is for one assigned commitment and can be used once.</p>{[...new Set(Object.values(state.participants))].map(person=><div key={person} className="action-row"><Button variant="secondary" disabled={busy} onClick={()=>void createInvite(person)}>Create link for {label(person)}</Button>{invites[person]&&<Button variant="ghost" onClick={()=>void copyInvite(invites[person])}>Copy invitation</Button>}</div>)}</details></article></div>}
        </section>
        <aside className="schedule-panel" hidden={!scheduleOpen} aria-label="Accepted schedule"><div className="header-actions"><h2 className="schedule-title">Accepted schedule</h2><button className="icon-button" aria-label="Close schedule" onClick={()=>setScheduleOpen(false)}><X size={18}/></button></div>{commitments.slice().sort((a,b)=>a.start-b.start).map(item=><div className="schedule-row" key={item.commitment_id}><time>{clock(item.start)}</time><span>{label(item.commitment_id)}{item.participant?` · ${label(item.participant)}`:""}</span></div>)}{activeProposal&&<><h3 className="schedule-title">Proposed changes</h3>{(activeProposal.changes||[]).map(change=><div className="schedule-row" key={change.commitment_id}><time>{clock(change.after_start)}</time><span>{label(change.commitment_id)}</span></div>)}</>}</aside>
      </div>
      {token&&<div className="composer-wrap"><BranchingReasoningChatInput value={message} onValueChange={setMessage} onSubmit={text=>void sendText(text)} disabled={busy||Boolean(review)} placeholder={wizard?"Answer Pursuit’s question…":isCoordinator?"Describe what changed…":"Report a change to your commitment…"} label="Write to Pursuit" /></div>}
    </section>
  </main>;
}
