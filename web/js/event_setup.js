(() => {
  const time = (text) => {
    const match = /\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b/i.exec(text);
    if (!match) return null;
    let hour=Number(match[1]), minute=Number(match[2]||0);
    if(hour<1||hour>12||minute>59)return null;
    hour=hour%12+(match[3].toLowerCase()==="pm"?12:0);
    return hour*60+minute;
  };
  const range=(text) => {
    const matches=[...text.matchAll(/\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b/gi)];
    if(matches.length<2)return null;
    const start=time(matches[0][0]),end=time(matches[1][0]);
    return start===null||end===null||start>=end?null:[start,end];
  };
  const clean=(text)=>text.trim().replace(/^(?:the|a|an)\s+/i,"").replace(/[,.!?]+$/g,"").trim();

  function createEventSetup(onCreate) {
    const state={step:"name",name:"",activities:[],participants:{},resources:[],current:null};
    const tell=(text)=>({kind:"question",text});
    function submit(raw){
      const value=String(raw||"").trim();
      if(!value)return tell("Write a reply so I can continue.");
      if(state.step==="name"){
        state.name=clean(value);
        if(state.name.length<2||state.name.length>120)return tell("Use an event name between 2 and 120 characters.");
        state.step="activity";
        return tell("What is the first commitment? Include its name, who is responsible, a clock time, and how long it takes. For example: Photography with Maya at 3 PM for 60 minutes.");
      }
      if(state.step==="activity"){
        const start=time(value),duration=/\b(\d{1,3})\s*(minutes?|mins?|hours?|hrs?)\b/i.exec(value);
        if(start===null||!duration)return tell("I need a clock time with AM or PM and a duration, such as ‘at 3 PM for 60 minutes’.");
        const head=clean(value.slice(0,value.toLowerCase().indexOf(duration[0].toLowerCase())));
        const withMatch=/\bwith\s+(.+)$/i.exec(head);
        const name=clean(withMatch?head.slice(0,withMatch.index):head.replace(/\b(?:at|starts? at)\s+.*$/i,""));
        const person=withMatch?clean(withMatch[1].replace(/\bat\s+.*$/i,"")):"";
        if(!name)return tell("Name the commitment, for example ‘Photography with Maya at 3 PM for 60 minutes’.");
        if(state.activities.some((item)=>item.name.toLowerCase()===name.toLowerCase()))return tell("That commitment name is already in the event. Use a different name.");
        const amount=Number(duration[1])*(/hours?|hrs?/i.test(duration[2])?60:1);
        if(!Number.isInteger(amount)||amount<1||amount>720||start+amount>1440)return tell("That time or duration falls outside one event day. Please clarify it.");
        state.current={name,duration:amount,start,person,resources:[]};
        if(!person){state.step="person";return tell("Who is responsible for “"+name+"”? Use a person or vendor name.");}
        state.step="window";return tell("Between what times may “"+name+"” move? Reply with a window such as 2 PM to 5 PM. If it must stay fixed, say fixed.");
      }
      if(state.step==="person"){
        state.current.person=clean(value);state.step="window";
        return tell("Between what times may “"+state.current.name+"” move? Reply with a window such as 2 PM to 5 PM. If it must stay fixed, say fixed.");
      }
      if(state.step==="window"){
        if(/^fixed$/i.test(value)){state.current.window=[state.current.start,state.current.start+state.current.duration];state.current.protected=true;}
        else {const found=range(value);if(!found)return tell("Please give both ends of the allowed time window, with AM or PM, or say fixed.");
          if(state.current.start<found[0]||state.current.start+state.current.duration>found[1])return tell("That window does not contain the accepted time and full duration. Please give a wider window or say fixed.");
          state.current.window=found;state.current.protected=false;}
        state.step="dependency";return tell("Does “"+state.current.name+"” need to happen after an earlier commitment? Name it, or say no dependency.");
      }
      if(state.step==="dependency"){
        if(!/^(?:no|none|no dependency|nothing)$/i.test(value)){
          const match=state.activities.find((item)=>item.name.toLowerCase()===clean(value.replace(/^after\s+/i,"")).toLowerCase());
          if(!match)return tell("I can only link this to a commitment already added. Name one of these: "+state.activities.map((item)=>item.name).join(", "));
          state.current.deps=[match.name];
        }else state.current.deps=[];
        state.step="resource";return tell("Does this commitment need a shared room, vehicle, or other resource? Name it, or say none.");
      }
      if(state.step==="resource"){
        if(!/^(?:no|none|nothing)$/i.test(value)){state.current.resources=[clean(value)];state.step="resourceWindow";
          return tell("When is “"+state.current.resources[0]+"” available? Give a start and end time with AM or PM.");}
        return finishActivity();
      }
      if(state.step==="resourceWindow"){
        const found=range(value);if(!found||found[0]>state.current.start||found[1]<state.current.start+state.current.duration)return tell("The resource window must include this commitment. Give a wider start and end time.");
        state.resources.push([state.current.resources[0],found[0],found[1]]);
        return finishActivity();
      }
      if(state.step==="more"){
        if(/^(?:yes|y|another|add one)$/i.test(value)){state.step="activity";return tell("Tell me the next commitment, responsible person, clock time, and duration.");}
        if(!/^(?:no|n|done|that is all|that's all)$/i.test(value))return tell("Reply yes to add another commitment, or no to review this event.");
        if(!state.activities.length)return tell("Add at least one commitment before creating the event.");
        state.step="confirm";
        return {kind:"review",name:state.name,activities:state.activities.map((item)=>({...item})),participants:{...state.participants},resource_windows:state.resources.slice()};
      }
      return tell("Review the summary and choose Create event, or start over.");
    }
    function finishActivity(){
      const c=state.current;
      state.activities.push({name:c.name,duration:c.duration,start:c.start,window:c.window,
        deps:c.deps||[],resources:c.resources,alternatives:[],consent_to_move:!c.protected,
        change_prohibited:!!c.protected,state:"PROPOSED"});
      state.participants[c.name]=c.person;state.current=null;state.step="more";
      return tell("Added “"+c.name+"” for “"+state.participants[c.name]+"”. Add another commitment?");
    }
    function confirm(){
      if(state.step!=="confirm")throw new Error("The event summary must be reviewed before creation.");
      const event={name:state.name,activities:state.activities,resource_windows:state.resources};
      onCreate({event,participants:{...state.participants}});
    }
    function updateActivity(index,patch){
      if(state.step!=="confirm"||!Number.isInteger(index)||!state.activities[index])throw new Error("Choose a commitment from the event review.");
      const old=state.activities[index],name=clean(String(patch.name??old.name)),person=clean(String(patch.participant??state.participants[old.name]));
      const start=patch.start===undefined?old.start:Number(patch.start),duration=patch.duration===undefined?old.duration:Number(patch.duration);
      const window=patch.window??old.window;
      if(name.length<1||name.length>100||state.activities.some((item,i)=>i!==index&&item.name.toLowerCase()===name.toLowerCase()))throw new Error("Use a unique commitment name.");
      if(!person||person.length>100)throw new Error("Add the person or vendor responsible.");
      if(!Number.isInteger(start)||start<0||!Number.isInteger(duration)||duration<1||duration>720||start+duration>1440)throw new Error("Use a valid time and duration within one day.");
      if(!Array.isArray(window)||window.length!==2||!window.every(Number.isInteger)||window[0]<0||window[0]>start||window[1]<start+duration||window[1]>1440)throw new Error("The allowed window must include the commitment and its full duration.");
      const protectedCommitment=Boolean(patch.change_prohibited??old.change_prohibited);
      const next={...old,name,start,duration,window,change_prohibited:protectedCommitment,consent_to_move:!protectedCommitment};
      state.activities[index]=next;
      if(name!==old.name){delete state.participants[old.name];for(const item of state.activities)item.deps=(item.deps||[]).map(dep=>dep===old.name?name:dep);}
      state.participants[name]=person;
      return {kind:"review",name:state.name,activities:state.activities.map(item=>({...item,deps:[...(item.deps||[])],resources:[...(item.resources||[])],window:[...item.window]})),participants:{...state.participants},resource_windows:state.resources.slice()};
    }
    const clock=(value)=>{const h=Math.floor(value/60);return (h%12||12)+":"+String(value%60).padStart(2,"0")+(h<12?" AM":" PM");};
    function summary(){return state.activities.map((item)=>item.name+" · "+state.participants[item.name]+" · "+clock(item.start)+" for "+item.duration+" minutes · allowed "+clock(item.window[0])+" to "+clock(item.window[1])+(item.change_prohibited?" · fixed commitment":"")+(item.deps.length?" · after "+item.deps.join(", "):"")+(item.resources.length?" · needs "+item.resources.join(", "):"")).join("\n")+(state.resources.length?"\nResource availability: "+state.resources.map(([name,start,end])=>name+" from "+clock(start)+" to "+clock(end)).join("; "):"");}
    return {submit,confirm,summary,updateActivity,get step(){return state.step;}};
  }
  window.PursuitEventSetup={createEventSetup};
})();
