const assert=require("node:assert/strict");
global.window=global;
require("../web/js/event_setup.js");

function buildActivity(wizard,line,window,dependency="no dependency",resource="none",resourceWindow=null){
  wizard.submit(line);wizard.submit(window);wizard.submit(dependency);
  wizard.submit(resource);
  if(resourceWindow)wizard.submit(resourceWindow);
}

let posted=null;
const setup=window.PursuitEventSetup.createEventSetup((value)=>{posted=value;});
setup.submit("Winter ceremony");
setup.submit("Photography with Maya at 3 PM for 60 minutes");
setup.submit("between 2 PM and 5 PM");
setup.submit("no dependency");
setup.submit("camera");
setup.submit("camera available from 1 PM to 6 PM");
setup.submit("yes");
setup.submit("Ceremony with Alex at 5 PM for 30 minutes");
setup.submit("fixed");
setup.submit("after Photography");
setup.submit("none");
setup.submit("no");
assert.equal(setup.step,"confirm");
assert.equal(posted,null,"event creation callback ran before explicit confirmation");
assert.match(setup.summary(),/Photography · Maya · 3:00 PM.*allowed 2:00 PM to 5:00 PM.*needs camera/);
assert.match(setup.summary(),/Ceremony · Alex · 5:00 PM.*fixed commitment.*after Photography/);
assert.match(setup.summary(),/camera from 1:00 PM to 6:00 PM/);
setup.confirm();
assert.equal(posted.event.activities.length,2);
assert.deepEqual(posted.event.activities[1].deps,["Photography"]);
assert.equal(posted.event.activities[1].change_prohibited,true);
assert.deepEqual(posted.event.resource_windows,[["camera",780,1080]]);
assert.equal(posted.participants.Photography,"Maya");

const unclear=window.PursuitEventSetup.createEventSetup(()=>{});
unclear.submit("Family gathering");
assert.match(unclear.submit("Photos with Jo at 25 PM for 90 minutes").text,/clock time/);
assert.match(unclear.submit("Photos with Jo at 3 PM for 90 minutes").text,/Between what times/);
assert.match(unclear.submit("between 4 PM and 2 PM").text,/both ends/);
console.log("conversational event setup checks: PASS");
