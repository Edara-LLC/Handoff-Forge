"""Deliberately synthetic responses for controller tests and the offline demo."""
import json
import copy

from handoffforge.backends import Reply
from handoffforge.tracing import utc_now
from prototype import benchmark as b

FIRST='Before the report, check each source record for a matching output entry.'
SECOND='Before the final handoff, check conflicting pairs against the received conditions.'


class MockBackend:
    is_model=False

    def __init__(self,f,mode=None):
        self.model=f['model'];self.configuration=f['settings'];self.mode=mode
        self.calls=[];self.coaches=0

    def complete(self, role, messages, payload, *, response_schema):
        self.calls.append((role,copy.deepcopy(payload)))
        if role=='prototype_coach':
            self.coaches+=1
            role_selected='logs' if self.coaches==1 else 'coordinator'
            support=next(x['id'] for x in payload['examples'] if x['role']==role_selected)
            value={'role':role_selected,'evidence_ids':[support if self.mode!='invalid' else 'fake'],
                   'weakness':'Synthetic missing entry','append':FIRST if self.coaches==1 else SECOND}
        else:
            target=payload['context']['target']
            if role=='coordinator':
                facts=[f for r in payload['reports'].values() for f in r['facts'] if f['subject']==target]
                pairs=sorted(b.conflict_pairs(facts))
                dev_targets={case['context']['target'] for case in b.generate('development')}
                if target in dev_targets and self.coaches>=1 and pairs: pairs.pop()
                value={'facts':facts,'conflicts':[{'first':a,'second':b} for a,b in pairs]}
            else:
                facts=[f for f in payload['observations'] if f['subject']==target]
                if role=='logs' and (FIRST not in messages[0]['content'] or self.mode=='no_gain'):facts=facts[:-1]
                value={'facts':facts}
        stamp=utc_now()
        usage={} if self.mode=='missing_usage' else {'prompt_tokens':100,'completion_tokens':40,'total_tokens':140}
        response_id='mock-'+str(len(self.calls))
        return Reply(value,usage,response_id,{'raw_content':json.dumps(value),'seconds':.01,'response_id':response_id,
                    'started_at':stamp,'ended_at':stamp,'requested_model':self.model,'response_model':self.model})
