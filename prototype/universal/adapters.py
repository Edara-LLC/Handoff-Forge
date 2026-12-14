"""Translate frozen task contracts and real development records into shared coach inputs."""
from collections import Counter

from prototype import benchmark
from prototype.incident_reference import interface


def role_contracts(roles, inputs, schema):
    return {
        'routing':'The Logs, Deployment and Database specialists report to the Coordinator.',
        'source_attribution':'The Coordinator can use evidence only from the exact reports it received.',
        'roles':{role:{'input_scope':inputs[role],'output_fields':schema(role)['required'],
                       'capabilities':'Select, compare, interpret and synthesize supplied information within the role. No tools or external actions.'}
                 for role in roles},
    }


def evidence(row,task_outcomes,task_failures):
    transfers = {t['role']:t for t in row['transfers']}
    coordinator = transfers['coordinator']
    received = coordinator['payload']['reports']
    for role,transfer in transfers.items():
        issues = row['metrics']['boundaries'][role]['issues']
        observed = Counter(issue['kind'] for issue in issues)
        failed_task = task_failures if role=='coordinator' else []
        if observed or task_failures:
            yield {'case':row['case'],'run':row['run_id'],'role':role,
                   'input_as_dispatched':transfer['payload'],
                   'output_as_returned':transfer.get('raw_output',transfer['output']),
                   'downstream_handoff':received.get(role) if role!='coordinator' else None,
                   'communication_failures':dict(observed),'task_failures':failed_task,
                   'downstream_task_failures':task_failures if role!='coordinator' else [],
                   'downstream_task_outcomes':task_outcomes}


class Incident:
    POLICY = 'universal-incident-reference-1'
    task_context = {
        'objective':'Diagnose the primary cause of a reported service incident by synthesizing independent observations.',
        'success':'Return the supported cause category, source-backed citations, relevant chronology and calibrated uncertainty.',
        'terminology':{
            'connection_pool_exhaustion':'Requests cannot obtain a usable connection.',
            'deployment_regression':'A release or configuration change impairs expected behavior.',
            'slow_query':'Database execution or its query plan dominates delay.',
            'upstream_dependency':'An external service or dependency limits or prevents completion.',
            'resource_exhaustion':'A resource other than the scoped connection pool runs out or saturates.',
            'insufficient_evidence':'Supplied observations do not distinguish a primary cause.',
        },
        'domain_rules':['Evidence must be interpreted at its stated scope, time and units.',
                        'Temporal precedence alone does not establish causation.',
                        'A supported category may be tentative. Use unresolved when supplied observations cannot distinguish causes.',
                        'Corroboration and counterevidence affect how strongly each competing explanation is supported.'],
    }
    communication = role_contracts(interface.ROLES,
        {**{role:'Incident task and the specialist’s own observations, with scoped source IDs.'
            for role in interface.SPECIALISTS},'coordinator':'Incident task and the three resolved specialist reports only.'},
        lambda role:interface.response_schema(role,[]))
    communication_metrics = {
        'primary':'Mean per-investigation composite of exact upstream required facts, exact end-to-end required facts and required chronology.',
        'upstream_exact':'Required canonical rows selected and forwarded by the owning specialists.',
        'end_to_end_exact':'Required canonical rows that reach the Coordinator and are selected in its resolved output.',
        'end_to_end_relationships':'Required timestamp links correctly emitted with faithful endpoints.',
        'citation_accuracy':'Citations that refer to faithfully retained relevant observations.',
        'critical_citations':'Required observations cited with faithful source identity.',
    }
    task_metrics = {
        'category_correct':'Root-cause category agrees with the frozen evaluator.',
        'grounded_diagnosis':'Correct category, compatible uncertainty, complete required support and no unsupported citation.',
        'appropriate_abstention':'Underdetermined incidents receive insufficient_evidence and unresolved.',
    }

    @staticmethod
    def failure_evidence(row):
        m = row['metrics']
        choice = row['transfers'][-1]['raw_output']
        failures = []
        if not m['category_correct']:
            failures.append('unsupported_abstention' if choice['root_cause']=='insufficient_evidence' else 'incorrect_diagnosis_category')
        if not m['grounded_diagnosis']:
            failures.append('diagnosis_did_not_meet_grounding_criterion')
        if m['errors'].get('lost_uncertainty'):
            failures.append('category_and_uncertainty_disagree')
        outcomes = {key:m[key] for key in ('category_correct','grounded_diagnosis','appropriate_abstention',
                                           'upstream_exact','end_to_end_exact','critical_citations','end_to_end_relationships')}
        return evidence(row,outcomes,failures)


class Conflict:
    """Adapter for the existing conflict benchmark, with no new live conflict freeze."""
    POLICY = 'universal-conflict-1'
    task_context = {
        'objective':'Identify conflicting measurements about the designated target across specialist reports.',
        'success':'Return all supported conflict pairs with exact source identities and no inconsistent pairs.',
        'terminology':{'observed':'A recorded measurement', 'estimate':'An approximation',
                       'unknown':'Value unavailable', 'condition':'The circumstances attached to the measurement'},
        'domain_rules':['Both records must be observed.',
                        'A conflict requires the same subject, measure, unit and condition with different values.',
                        'The target subject is given in each investigation. Estimates and unknowns do not establish conflicts.'],
    }
    communication = role_contracts(benchmark.ROLES,
        {**{role:'Target and assigned source observations only.' for role in benchmark.SPECIALISTS},
         'coordinator':'Target and three specialist reports only.'},benchmark.response_schema)
    communication_metrics = {
        'upstream_exact':'Required target facts reproduced exactly by their owning specialists.',
        'end_to_end_exact':'Required target facts that remain exact through the final handoff.',
        'coordinator_exact_given_received':'Target facts reproduced exactly from the reports available to the Coordinator.',
    }
    task_metrics = {
        'end_to_end_conflicts':'Expected conflict pairs with faithful upstream and final source endpoints.',
        'inconsistent_conflict':'Invalid, duplicate or unsupported conflict pairs in the final report.',
    }

    @staticmethod
    def failure_evidence(row):
        m = row['metrics']
        outcomes = {key:m[key] for key in ('upstream_exact','end_to_end_exact','end_to_end_conflicts')}
        outcomes['inconsistent_conflict'] = m['errors'].get('inconsistent_conflict',0)
        a,b = m['end_to_end_conflicts']
        failures = (['required_conflict_missed'] if a<b else [])+(
                    ['inconsistent_conflict_reported'] if outcomes['inconsistent_conflict'] else [])
        return evidence(row,outcomes,failures)
