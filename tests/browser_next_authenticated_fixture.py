from __future__ import annotations
import base64, copy, json, os, threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright
from browser_product_presentation import participant_state

ROOT=Path(__file__).resolve().parents[1]
WEB=ROOT/'frontend'/'out'
E=json.loads((ROOT/'web'/'judge-evidence.json').read_text(encoding='utf-8'))
STEPS=E['steps']
STATES={x['action']:x['state'] for x in STEPS}
ACTIVE=next(x['state'] for x in reversed(STEPS) if x['action']=='activate_current')
READY=next(x['state'] for x in STEPS if x['action']=='approve' and x['state']['proposals'][-1]['state']=='PROPOSED' and len(x['state']['valid_approvals'].get(x['state']['proposals'][-1]['proposal_id'],[]))==2 and len(x['state']['proposals'])==2)
PHOTO_RESPONSE=STATES['photography_window']['incoming_disruptions'][-1]
OUT=Path(os.environ.get('TEMP','/tmp'))/'pursuit-next-authenticated-fixtures'
OUT.mkdir(parents=True,exist_ok=True)
AUTH={'apiBaseUrl':'https://pursuit.fixture.test','cognitoDomain':'https://cognito.fixture.test','clientId':'fixture-only','userPoolId':'fixture-only','issuer':'https://cognito.fixture.test/pool','redirectUris':{'coordinator':'http://127.0.0.1/callback','participant':'http://127.0.0.1/callback'},'logoutUris':{'coordinator':'http://127.0.0.1/logout','participant':'http://127.0.0.1/logout'}}
class Quiet(SimpleHTTPRequestHandler):
    def log_message(self,*_): pass

def display_time(minutes):
    hour=(minutes//60)%12 or 12
    return f'{hour}:{minutes%60:02d} {"PM" if minutes%1440>=720 else "AM"}'

def reported_winter_snapshot():
    """Sanitized state matching the three commitments reported from live AWS."""
    state=copy.deepcopy(ACTIVE)
    owners={'arrival':'Rahul','photos':'Maya','ceremony':'Priya'}
    starts={'arrival':935,'photos':955,'ceremony':990}
    state['accepted_plan']['commitments']=[
        {**item,'start':starts[item['commitment_id']], 'participant':owners[item['commitment_id']]}
        for item in state['accepted_plan']['commitments'] if item['commitment_id'] in owners
    ]
    state['event']['activities']=[
        item for item in state['event']['activities'] if item['name'] in owners
    ]
    state['participants']=owners
    # The old condition/version heuristic treated an assumption absent from
    # proposal requirements as new, even though the persisted plan is unblocked.
    state['incoming_disruptions'].append({
        'disruption_id':'reported-winter-condition','assumption':'weather:photography',
        'version':1,'affected_commitments':['photos'],'window_updates':[],
        'resource_windows':None,'commitment_id':None,
    })
    return state

def assert_fit(page,width):
    values=page.evaluate("""() => ({width:innerWidth,scrollWidth:document.documentElement.scrollWidth,header:document.querySelector('.conversation-header')?.getBoundingClientRect().toJSON(),actions:document.querySelector('.header-actions')?.getBoundingClientRect().toJSON(),composer:document.querySelector('.composer-wrap')?.getBoundingClientRect().toJSON(),input:document.querySelector('.composer textarea')?.getBoundingClientRect().toJSON()})""")
    assert values['scrollWidth']<=width,values
    for key in ('header','actions','composer','input'):
        box=values.get(key)
        if box: assert box['left']>=0 and box['right']<=width and box['width']>0,{'region':key,**values}

def main():
    server=ThreadingHTTPServer(('127.0.0.1',0),partial(Quiet,directory=str(WEB)))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    base=f'http://127.0.0.1:{server.server_port}'; AUTH['redirectUris']={'coordinator':'https://app.fixture.test/coordinator.html','participant':'https://app.fixture.test/participant.html'}; AUTH['logoutUris']=AUTH['redirectUris']
    calls=[]; api_responses=[]; page_errors=[]
    def open_page(browser,role,state=None,event=True,width=390,legacy=False,event_key=None,reports_forbidden=False):
        context=browser.new_context(viewport={'width':width,'height':844})
        page=context.new_page();page.set_default_timeout(4000);page.on('pageerror',lambda exc:page_errors.append(f'{role}/{width}: {exc}\n{exc.stack}'))
        page.route('**/auth-config.js',lambda r:r.fulfill(status=200,content_type='application/javascript',body='window.PURSUIT_AUTH_CONFIG='+json.dumps(AUTH)+';'))
        claims=base64.urlsafe_b64encode(json.dumps({'email':f'{role}@fixture.test','sub':'fixture-subject'}).encode()).decode().rstrip('=')
        page.route('https://cognito.fixture.test/oauth2/token',lambda r:r.fulfill(status=200,content_type='application/json',body=json.dumps({'access_token':'fixture-only','id_token':f'x.{claims}.x','expires_in':3600})))
        page.route('https://cognito.fixture.test/logout**',lambda r:r.fulfill(status=200,content_type='text/html',body='Signed out'))
        def api(route,request):
            path=urlparse(request.url).path;method=request.method
            if path.endswith('/events') and method=='POST':
                body=request.post_data_json;calls.append((method,path,body));data={'event_id':'fixture-created'}
            elif path.endswith('/invitations/accept'): calls.append((method,path,request.post_data_json));data={'status':'MEMBER_ADDED'}
            elif '/invitations' in path and method=='POST': calls.append((method,path,request.post_data_json));data={'invitation_url':base+'/participant.html?event=fixture#invite=opaque-fixture'}
            elif path.endswith('/proposals') and method=='POST': calls.append((method,path,request.post_data_json));data={'status':'PROPOSED','search_status':'FEASIBLE','proposal_id':STATES['propose_first']['proposals'][-1]['proposal_id']}
            elif path.endswith('/disruption-drafts/preview'):
                calls.append((method,path,request.post_data_json));data={'decision':'DRAFT','certainty':'OBSERVED','target':'photos','target_kind':'activity_window','based_on_revision':state['revision'],'disruption':PHOTO_RESPONSE}
            elif path.endswith('/disruption-drafts') and method=='POST': calls.append((method,path,request.post_data_json));data={'decision':'SUBMITTED','status':'PENDING'}
            elif path.endswith('/decision') and method=='POST': calls.append((method,path,request.post_data_json));data={'status':'APPROVED'}
            elif path.endswith('/activate') and method=='POST': calls.append((method,path,request.post_data_json));data={'status':'ACTIVATED'}
            elif path.endswith('/members') and method=='POST': calls.append((method,path,request.post_data_json));data={'status':'MEMBER_ADDED'}
            elif path.endswith('/whatsapp/drafts'):
                calls.append((method,path,None))
                if reports_forbidden:return route.fulfill(status=403,content_type='application/json',body=json.dumps({'error':'coordinator permission required'}))
                data={'drafts':[]}
            elif path.endswith('/events/fixture-created'): data={'event_id':'fixture-created','revision':1,'event':{'name':'Winter wedding','activities':[],'resource_windows':[]},'participants':{},'accepted_plan':{'commitments':[]},'incoming_disruptions':[],'proposals':[],'valid_approvals':{}}
            elif method=='GET' and '/events/' in path:
                if path.endswith('/events/fixture') and state is not None: calls.append((method,path,None));data=state
                else: return route.fulfill(status=403,content_type='application/json',body=json.dumps({'error':'Access denied'}))
            elif method=='OPTIONS': return route.fulfill(status=200)
            else: calls.append((method,path,request.post_data_json if method=='POST' else None));data={}
            if path.endswith('/disruption-drafts/preview'):
                api_responses.append((path,copy.deepcopy(data)))
            return route.fulfill(status=200,content_type='application/json',body=json.dumps(data))
        page.route('https://pursuit.fixture.test/**',api)
        prefix='coordinator' if role=='coordinator' else 'participant';event_id=event_key if event_key is not None else ('fixture' if event else '')
        if legacy and role=='coordinator':
            page.add_init_script(f"sessionStorage.setItem('pursuit.coord.state','fixture-state');sessionStorage.setItem('pursuit.coord.verifier','fixture-verifier');localStorage.setItem('pursuit.coord.lastEvent','{event_id}');")
        elif legacy:
            page.add_init_script(f"sessionStorage.setItem('pursuit.pkce.state','fixture-state');sessionStorage.setItem('pursuit.pkce.verifier','fixture-verifier');sessionStorage.setItem('pursuit.event','{event_id}');")
        else:
            page.add_init_script(f"sessionStorage.setItem('pursuit.{prefix}.state','fixture-state');sessionStorage.setItem('pursuit.{prefix}.verifier','fixture-verifier');sessionStorage.setItem('pursuit.{prefix}.event','{event_id}');")
        suffix='?code=fixture&state=fixture-state'+(f'&event={event_id}' if event and not legacy else '')+('#invite=opaque-fixture' if role=='participant' and event and not legacy else '')
        page.goto(f'{base}/{role}.html{suffix}',wait_until='domcontentloaded')
        page.wait_for_timeout(700)
        return context,page
    try:
      with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        # Regression: a normal question response carries kind="question" and must not be rendered as a review.
        for width in (360,390,1440):
          ctx,page=open_page(browser,'coordinator',None,False,width)
          assert_fit(page,width)
          assert page.locator('textarea[aria-label="Write to Pursuit"]').count()==1, {'body':page.locator('body').inner_text(),'errors':page_errors,'url':page.url}
          page.get_by_role('button',name='Create a new event').click()
          page.locator('textarea[aria-label="Write to Pursuit"]').fill('Winter wedding')
          page.get_by_role('button',name='Send message').click()
          page.get_by_text('What is the first commitment?',exact=False).wait_for()
          assert page.get_by_text('Review the event before creating it').count()==0
          box=page.locator('textarea[aria-label="Write to Pursuit"]')
          for answer in ('Photography with Maya at 3 PM for 60 minutes','2 PM to 5 PM','no dependency','none'):
            box.fill(answer);page.get_by_role('button',name='Send message').click()
          page.get_by_role('button',name='Review event').click()
          page.get_by_role('button',name='Create event').click()
          page.wait_for_timeout(200);assert any(c[1]=='/events' and c[0]=='POST' for c in calls), {'body':page.locator('body').inner_text(),'calls':calls}
          created=next(c for c in calls if c[1]=='/events' and c[0]=='POST')
          assert created[2]['event']['name']=='Winter wedding' and created[2]['participants']['Photography']=='Maya'
          page.screenshot(path=str(OUT/f'event-question-{width}.png'),full_page=True);ctx.close()
          ctx,page=open_page(browser,'coordinator',copy.deepcopy(STATES['arrival']),True,width)
          page.get_by_role('button',name='Find a workable schedule').click()
          page.wait_for_timeout(100)
          call=next(c for c in calls if c[1].endswith('/proposals'))
          assert call[2]['search_bound']==40000 and call[2]['approval_ttl_seconds']==3600
          ctx.close()
          ctx,page=open_page(browser,'coordinator',copy.deepcopy(STATES['propose_second']),True,width)
          page.get_by_text('Invite participants').click();page.get_by_role('button',name='Create link for photographer').click()
          page.get_by_text('Copy invitation').wait_for()
          assert any(c[1].endswith('/invitations') and c[2]=={'participant':'photographer','expires_in_seconds':86400} for c in calls)
          page.screenshot(path=str(OUT/f'invitations-{width}.png'),full_page=True);ctx.close()
          ctx,page=open_page(browser,'participant',participant_state(STATES['propose_second'],'photographer'),True,width)
          name,start,end=PHOTO_RESPONSE['window_updates'][0]
          report=f'{name.title()} available from {display_time(start)} until {display_time(end)}'
          box=page.locator('textarea[aria-label="Write to Pursuit"]');box.fill(report);page.get_by_role('button',name='Send message').click()
          page.get_by_role('button',name='Send to coordinator').click();page.wait_for_timeout(300)
          assert any(c[1].endswith('/disruption-drafts/preview') and c[2]=={'message':report} for c in calls)
          preview=next(response for path,response in reversed(api_responses) if path.endswith('/disruption-drafts/preview'))
          returned_name,returned_start,returned_end=preview['disruption']['window_updates'][0]
          assert report==f'{returned_name.title()} available from {display_time(returned_start)} until {display_time(returned_end)}'
          assert f'{returned_name.title()} is now available from {display_time(returned_start)} to {display_time(returned_end)}.' in page.locator('.thread').inner_text()
          assert any(c[1].endswith('/disruption-drafts') and c[2].get('expected_revision')==STATES['propose_second']['revision'] for c in calls), {'calls':calls,'body':page.locator('.thread').inner_text()}
          page.screenshot(path=str(OUT/f'disruption-{width}.png'),full_page=True);ctx.close()
          ctx,page=open_page(browser,'coordinator',copy.deepcopy(STATES['propose_second']),True,width)
          text=page.locator('.thread').inner_text();assert 'Approval still valid \u00b7 Shuttle' in text and 'Approval needs renewal \u00b7 Photographer' in text
          page.screenshot(path=str(OUT/f'selective-approval-{width}.png'),full_page=True);ctx.close()
          for who in ('photographer','shuttle'):
            ctx,page=open_page(browser,'participant',participant_state(STATES['propose_second'],who),True,width)
            assert page.get_by_role('button',name='Yes, I can').count()==(1 if who=='photographer' else 0)
            if who=='photographer': page.get_by_role('button',name='Yes, I can').click();assert any(c[1].endswith('/decision') and c[2]=={'decision':'APPROVE'} for c in calls)
            page.screenshot(path=str(OUT/f'{who}-approval-{width}.png'),full_page=True);ctx.close()
          ctx,page=open_page(browser,'coordinator',copy.deepcopy(READY),True,width)
          page.get_by_role('button',name='Activate this schedule').click()
          assert any(c[1].endswith('/activate') for c in calls)
          page.screenshot(path=str(OUT/f'activation-request-{width}.png'),full_page=True);ctx.close()
          ctx,page=open_page(browser,'coordinator',copy.deepcopy(ACTIVE),True,width)
          assert 'This schedule is active' in page.locator('.thread').inner_text()
          assert page.get_by_role('button',name='Find a workable schedule').count()==0
          page.screenshot(path=str(OUT/f'activated-{width}.png'),full_page=True);ctx.close()
          reported=reported_winter_snapshot()
          ctx,page=open_page(browser,'coordinator',reported,True,width)
          schedule=page.locator('.thread').inner_text()
          for expected in ('3:35 PM  Arrival','3:55 PM  Photos','4:30 PM  Ceremony'):
            assert expected in schedule, {'missing':expected,'schedule':schedule}
          assert page.get_by_role('button',name='Find a workable schedule').count()==0, schedule
          ctx.close()
          for owner,expected,private in (
            ('Rahul','3:35 PM  Arrival',('Photos','Ceremony')),
            ('Maya','3:55 PM  Photos',('Arrival','Ceremony')),
            ('Priya','4:30 PM  Ceremony',('Arrival','Photos')),
          ):
            scoped=participant_state(reported,owner)
            ctx,page=open_page(browser,'participant',scoped,True,width)
            schedule=page.locator('.thread').inner_text()
            assert expected in schedule, {'owner':owner,'expected':expected,'schedule':schedule}
            for hidden in private:
              assert hidden not in schedule, {'owner':owner,'private_commitment':hidden,'schedule':schedule}
            ctx.close()
          changed=copy.deepcopy(ACTIVE)
          next_disruption=copy.deepcopy(PHOTO_RESPONSE)
          next_disruption['version']=max((item.get('version',0) for item in changed['incoming_disruptions']),default=0)+1
          changed['incoming_disruptions'].append(next_disruption)
          changed['blocked_commitments']=next_disruption['affected_commitments']
          ctx,page=open_page(browser,'coordinator',changed,True,width)
          assert page.get_by_role('button',name='Find a workable schedule').count()==1
          ctx.close()
        for role,prior in (('coordinator',copy.deepcopy(STATES['propose_second'])),('participant',participant_state(STATES['propose_second'],'photographer'))):
          ctx,page=open_page(browser,role,prior,True,390,legacy=True)
          page.get_by_text('Current schedule').wait_for()
          assert any(c[0]=='GET' and c[1].endswith('/events/fixture') for c in calls)
          page.get_by_role('button',name='Settings').click()
          page.get_by_text('Open another event').wait_for()
          page.screenshot(path=str(OUT/f'settings-{role}-390.png'),full_page=True)
          if role=='coordinator':
            page.get_by_text('Advanced membership controls').click()
            page.locator('#member-subject').fill('fixture-subject')
            page.locator('#member-label').select_option(label='Photographer')
            page.get_by_role('button',name='Grant event access').click()
            assert any(c[1].endswith('/members') and c[2]=={'subject':'fixture-subject','role':'PARTICIPANT','participant':'photographer'} for c in calls)
            page.get_by_role('button',name='Start a new event').click()
            page.get_by_text('What should we call your event?').wait_for()
          ctx.close()
        for role,prior in (('coordinator',copy.deepcopy(STATES['propose_second'])),('participant',participant_state(STATES['propose_second'],'photographer'))):
          ctx,page=open_page(browser,role,prior,False,390)
          page.locator('#event-code').fill('fixture')
          page.get_by_role('button',name='Open event').click()
          page.get_by_text('Current schedule').wait_for()
          ctx.close()
        ctx,page=open_page(browser,'participant',None,True,390,event_key='not-yours')
        page.get_by_text('does not have permission to open this event',exact=False).wait_for()
        ctx.close()
        assert not page_errors,'\n'.join(page_errors)
        # Cognito identity is display-only, sourced from the returned OIDC identity token.
        ctx,page=open_page(browser,'coordinator',copy.deepcopy(ACTIVE),True,390)
        assert page.get_by_text('Signed in as coordinator@fixture.test').count()==1
        assert page.get_by_role('button',name='Switch account').is_visible()
        page.get_by_role('button',name='Switch account').click()
        page.wait_for_url('**/logout?**')
        assert 'client_id=fixture-only' in page.url and 'logout_uri=' in page.url
        ctx.close()
        # A coordinator-only report 403 is explained once; polling does not repeat that forbidden call.
        before=sum(1 for call in calls if call[1].endswith('/whatsapp/drafts'))
        ctx,page=open_page(browser,'coordinator',copy.deepcopy(ACTIVE),True,390,reports_forbidden=True)
        warning=page.get_by_role('alert')
        warning.get_by_text('does not have permission to view coordinator reports',exact=False).wait_for()
        page.wait_for_timeout(16000)
        after=sum(1 for call in calls if call[1].endswith('/whatsapp/drafts'))
        assert after-before==1,{'forbidden_report_requests':after-before}
        ctx.close()
        browser.close()
    finally: server.shutdown()
    print(json.dumps({'result':'PASS','execution':'local browser; OAuth and API responses intercepted; event snapshots from recorded production-engine evidence','screenshots':str(OUT),'widths':[360,390,1440],'api_calls':len(calls),'page_errors':page_errors},indent=2))
if __name__=='__main__': main()
