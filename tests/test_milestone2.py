"""Non-LLM tests. Fault injection here tests detection, not benchmark outcomes."""
import copy
from datetime import datetime, timedelta, timezone
import json
import re
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from handoffforge.backends import DemoBackend, Reply, LiveBackend
from handoffforge.evidence import DEVELOPMENT, analyze_run, read_json, set_coverage, validate_dataset
from handoffforge.pilot import BoundedBackend, CALL_LIMIT, PILOT_CASES, run_pilot
from handoffforge.protocol import fingerprint
from handoffforge.runner import PROJECT_ROOT, RunFailed, run_incident
from handoffforge.storage import write_json


class FixtureBackend(DemoBackend):
    """Complete provenance fixtures; no measured model performance."""
    def __init__(self, omit=None, fail=None, wrong=False):
        self.omit, self.fail, self.wrong = omit, fail, wrong
    def complete(self, role, messages, payload):
        if role == self.fail:
            raise TimeoutError("unit-test injected timeout")
        if role == "coordinator":
            ids = [eid for r in payload["reports"] for f in r["findings"] for eid in f["evidence_ids"]]
            return Reply({"root_cause": "upstream_dependency" if self.wrong else "slow_query", "confidence": .7,
                          "summary": "Query scans the enlarged table without a customer index; connection acquisition is normal.",
                          "evidence_ids": ids, "recommended_actions": ["Check index plan"], "uncertainty": ["Synthetic fixture"]})
        return Reply({"agent": role, "findings": [{"summary": o.get("message", json.dumps(o)), "evidence_ids": [o["id"]]}
                      for o in payload["observations"] if o["id"] != self.omit], "hypotheses": [], "recommended_checks": []})


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=PROJECT_ROOT)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cases, self.answers, self.annotations = validate_dataset()
        self.case = self.cases[2]
        self.key = self.annotations["cases"][self.case["id"]]
        self.answer = self.answers[self.case["id"]]
    def execute(self, backend=None):
        return Path(run_incident(self.case, backend or FixtureBackend(), self.root)["output_dir"])
    def analyze(self, directory, review=None):
        return analyze_run(directory, self.answer, self.key, review)
    def mutate_trace(self, directory, mutate):
        events = [json.loads(l) for l in (directory / "trace.jsonl").read_text().splitlines()]
        mutate(events)
        (directory / "trace.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    def review(self, directory):
        return {"run_id": read_json(directory / "metadata.json")["run_id"], "annotation_fingerprint": fingerprint(self.key),
                "reviewer": "unit-test fixture", "method": "test only", "criteria": {
                    r["id"]: {"verdict": "pass", "reason": "test fixture statement", "source_ids": r["evidence_ids"],
                              "output_quotes": ["Query scans the enlarged table"]} for r in self.key["explanation_rubric"]}, "failures": []}
    def test_ten_development_cases_and_fixed_pilot(self):
        self.assertEqual(len(self.cases), 10)
        self.assertEqual(PILOT_CASES, ("M2-D03", "M2-D02", "M2-D10"))
        self.assertTrue(set(PILOT_CASES) <= set(self.answers))
    def test_all_sources_timestamped_and_units_defined(self):
        for case in self.cases:
            for ch in ("logs", "deployments", "database_metrics"):
                for o in case[ch]:
                    self.assertIsNotNone(datetime.fromisoformat(o["time"]).tzinfo)
                    if ch == "database_metrics": self.assertTrue(o["unit"] and o["scope"])
    def test_scenario_arithmetic_and_timezone_review(self):
        c=self.cases[1]; text=c['deployments'][0]['message']
        before,after=map(int,re.search(r'from (\d+) to (\d+)',text).groups())
        minimum=int(re.search(r'minimum of (\d+)',text).group(1)); cap=c['database_metrics'][0]['value']
        self.assertGreater(after*minimum,cap);self.assertLess(before*minimum,cap)
        c=self.cases[5]; source_expiry=re.search(r'expires_at=([^ ]+)',c['logs'][0]['message']).group(1)
        offset=int(re.search(r'UTC\+(\d+):00',c['deployments'][0]['message']).group(1))
        parsed=datetime.fromisoformat(source_expiry.replace('Z','')).replace(tzinfo=timezone(timedelta(hours=offset)))
        debug_hour=int(re.search(r'corresponding to (\d+):00Z',c['logs'][0]['message']).group(1))
        self.assertEqual(parsed.astimezone(timezone.utc).hour,debug_hour)
        c=self.cases[7]; rates=list(map(int,re.findall(r'(\d+)/s',c['logs'][1]['message'])))
        attempts={'four':4}[re.search(r'up to (\w+) attempts',c['logs'][0]['message']).group(1)]
        self.assertEqual(rates[0]*attempts,rates[1])
    def test_truth_and_rubrics_never_in_agent_input(self):
        d = self.execute()
        events = [json.loads(l) for l in (d / "trace.jsonl").read_text().splitlines()]
        for e in events:
            if e["event"] != "model_request": continue
            p = json.loads(e["payload"]["messages"][1]["content"])
            self.assertEqual(set(p), {"incident", "reports"} if e["recipient"] == "coordinator" else {"incident", "observations"})
            self.assertEqual(set(p["incident"]), {"id", "summary"})
    def test_delivery_and_discovery_are_separate(self):
        a = self.analyze(self.execute())
        self.assertEqual(a["metrics"]["delivery_retention_ids"], 1)
        self.assertTrue(a["metrics"]["received_sufficient_set_ids"])
        self.assertTrue(all(r["discovered"] is None for r in a["evidence_ledger"]))
        self.assertEqual(a["metrics"]["explanation_sufficiency"], "unreviewed")
    def test_citation_omission_not_automatically_communication_failure(self):
        d = self.execute()
        def modify(events):
            for e in events:
                if e["event"] == "diagnosis_delivered": e["payload"]["evidence_ids"] = ["L1"]
        self.mutate_trace(d, modify)
        r = read_json(d / "result.json"); r["diagnosis"]["evidence_ids"] = ["L1"]; write_json(d / "result.json", r)
        a = self.analyze(d)
        self.assertEqual(a["metrics"]["delivery_retention_ids"], 1)
        self.assertLess(a["metrics"]["final_citation_sufficient_set_coverage_ids"], 1)
        self.assertEqual(a["findings"], [])
    def test_completed_specialist_id_omission_detected(self):
        a = self.analyze(self.execute(FixtureBackend(omit="D2")))
        self.assertEqual(a["primary_break"], "specialist_omission")
        self.assertEqual(a["findings"][0]["evidence_id"], "D2")
    def test_actual_input_is_delivery_authority(self):
        d = self.execute()
        def modify(events):
            for e in events:
                if e["event"] == "model_request" and e["recipient"] == "coordinator":
                    p = json.loads(e["payload"]["messages"][1]["content"])
                    p["reports"][0]["recommended_checks"] = ["altered in transit"]
                    e["payload"]["messages"][1]["content"] = json.dumps(p)
        self.mutate_trace(d, modify)
        a = self.analyze(d)
        self.assertEqual(a["primary_break"], "delivery_gap")
        self.assertEqual(a["metrics"]["delivery_retention_ids"], 1)  # IDs alone miss text changes.
    def test_assignment_input_boundary_tampering_rejected(self):
        d = self.execute()
        def modify(events):
            e = next(e for e in events if e["event"] == "model_request")
            p = json.loads(e["payload"]["messages"][1]["content"]); p["ground_truth"] = "wrong"
            e["payload"]["messages"][1]["content"] = json.dumps(p)
        self.mutate_trace(d, modify)
        with self.assertRaises(ValueError): self.analyze(d)
    def test_interrupted_run_does_not_score_a_prediction(self):
        d = self.execute(); (d / "state.json").unlink()
        a = self.analyze(d)
        self.assertEqual(a["run_status"], "incomplete")
        self.assertIsNone(a["metrics"]["diagnosis_category_correct"])
    def test_failed_specialist_is_operational_not_missing_delivery(self):
        with self.assertRaises(RunFailed) as exc: self.execute(FixtureBackend(fail="database"))
        a = self.analyze(exc.exception.run_dir)
        self.assertIsNone(a["metrics"]["delivery_retention_ids"])
        self.assertFalse(any(f["category"] == "delivery_gap" for f in a["findings"]))
        self.assertIsNotNone(a["operational_failure"])
    def test_unknown_citation_rejected(self):
        d = self.execute()
        def modify(events):
            for e in events:
                if e["event"] == "diagnosis_delivered": e["payload"]["evidence_ids"].append("UNKNOWN")
        self.mutate_trace(d, modify)
        with self.assertRaises(ValueError): self.analyze(d)
    def test_trace_sequence_mismatch_rejected(self):
        d = self.execute(); self.mutate_trace(d, lambda e: e[0].update(sequence=42))
        with self.assertRaises(ValueError): self.analyze(d)
    def test_empty_denominator_unknown(self):
        d = self.execute(FixtureBackend(fail=None))
        a = self.analyze(d)
        self.assertIsNotNone(a["metrics"]["delivery_retention_ids"])
        from handoffforge.evidence import ratio
        self.assertIsNone(ratio(0, 0))
    def test_alternative_sufficient_sets(self):
        k = {"diagnostic_sets": [["a", "b"], ["c"]]}
        self.assertEqual(set_coverage({"c"}, k), 1)
        self.assertEqual(set_coverage({"a"}, k), .5)
    def test_wrong_category_remains_unresolved_without_semantic_review(self):
        a = self.analyze(self.execute(FixtureBackend(wrong=True)))
        self.assertEqual(a["primary_break"], "unresolved_diagnosis_error")
    def test_grounded_rubric_review(self):
        d = self.execute(); a = self.analyze(d, self.review(d))
        self.assertEqual(a["metrics"]["explanation_sufficiency"], "sufficient")
        self.assertTrue(a["metrics"]["mechanism_correct"])
    def test_review_fabricated_quote_rejected(self):
        d = self.execute(); r = self.review(d); r["criteria"]["mechanism"]["output_quotes"] = ["not in real output"]
        with self.assertRaises(ValueError): self.analyze(d, r)
    def test_review_wrong_fingerprint_rejected(self):
        d = self.execute(); r = self.review(d); r["annotation_fingerprint"] = "bad"
        with self.assertRaises(ValueError): self.analyze(d, r)
    def test_partial_review_is_uncertain(self):
        d = self.execute(); r = self.review(d); r["criteria"]["discrimination"]["verdict"] = "uncertain"
        self.assertEqual(self.analyze(d, r)["metrics"]["explanation_sufficiency"], "uncertain")
    def test_pilot_reserves_before_transport_and_caps_calls(self):
        journal = {"attempts": []}; persisted = []
        b = BoundedBackend(FixtureBackend(), journal, lambda: persisted.append(copy.deepcopy(journal)))
        payload = {"observations": []}
        for _ in range(CALL_LIMIT): b.complete("logs", [], payload)
        self.assertEqual(persisted[0]["attempts"][0]["status"], "reserved")
        with self.assertRaises(RuntimeError): b.complete("logs", [], payload)
        self.assertEqual(len(journal["attempts"]), 24)
    def test_pilot_failed_attempt_consumes_allowance(self):
        journal = {"attempts": []}; b = BoundedBackend(FixtureBackend(fail="logs"), journal, lambda: None)
        with self.assertRaises(TimeoutError): b.complete("logs", [], {"observations": []})
        self.assertEqual(len(journal["attempts"]), 1)
        self.assertEqual(journal["attempts"][0]["status"], "failed")
    def test_existing_pilot_lock_blocks_calls(self):
        (self.root / "pilot.lock").write_text("already started")
        with self.assertRaises(FileExistsError): run_pilot(self.root, FixtureBackend())
    def test_generation_defaults_preserve_baseline(self):
        b = LiveBackend(model="fixture", base_url="http://localhost:8000/v1")
        self.assertEqual(b.generation, {})
        self.assertNotIn("temperature", b.configuration)
        for invalid in (True, -1, 3, float("nan")):
            with self.assertRaises(ValueError): LiveBackend(model="fixture", base_url="http://localhost:8000/v1", temperature=invalid)

    def test_fact_omission_detected_even_when_id_is_present(self):
        d = self.execute(); r = self.review(d)
        r['facts'] = {'L1.acquisition': {'verdict': 'omitted', 'reason': 'Fixture reports source but drops acquisition time',
                                      'report_quotes': ['execution is 3ms']}}
        # Use a real substring in fixture observation, then deliberately shorten its delivered/model finding.
        def modify(events):
            for e in events:
                if e['event'] == 'model_response' and e['sender'] == 'logs':
                    e['payload']['value']['findings'][0]['summary'] = 'Query execution 2300ms'
                if e['event'] == 'handoff' and e['sender'] == 'logs': e['payload']['findings'][0]['summary'] = 'Query execution 2300ms'
                if e['event'] == 'model_request' and e['recipient'] == 'coordinator':
                    p = json.loads(e['payload']['messages'][1]['content']); p['reports'][0]['findings'][0]['summary'] = 'Query execution 2300ms'
                    e['payload']['messages'][1]['content'] = json.dumps(p)
        self.mutate_trace(d, modify)
        r['facts']['L1.acquisition']['report_quotes'] = ['Query execution 2300ms']
        a = self.analyze(d, r)
        self.assertTrue(next(x for x in a['evidence_ledger'] if x['evidence_id'] == 'L1')['reported'])
        self.assertTrue(any(x.get('fact_id') == 'L1.acquisition' for x in a['findings']))
        self.assertIsNone(a['metrics']['fact_reporting_coverage'])  # Remaining facts unreviewed.

    def test_fact_review_invented_quote_rejected(self):
        d = self.execute(); r = self.review(d)
        r['facts'] = {'L1.acquisition': {'verdict': 'preserved', 'reason': 'test', 'report_quotes': ['invented quote']}}
        with self.assertRaises(ValueError): self.analyze(d, r)

    def test_failed_run_overall_reporting_is_unknown(self):
        with self.assertRaises(RunFailed) as exc: self.execute(FixtureBackend(fail='database'))
        a=self.analyze(exc.exception.run_dir)
        self.assertIsNone(a['metrics']['specialist_reporting_coverage_ids'])
        self.assertIsNone(a['metrics']['delivery_payloads_intact'])

    def test_nonpublic_incident_cannot_be_exported(self):
        from handoffforge.lens_export import saved_calls
        d=self.execute(); case=read_json(d/'incident.json');case['id']='PRIVATE-CASE'
        write_json(d/'incident.json',case)
        meta=read_json(d/'metadata.json');meta['case_fingerprint']=fingerprint(case);write_json(d/'metadata.json',meta)
        with self.assertRaisesRegex(ValueError,'public development'): saved_calls(d)

    def test_report_contract_failure_has_specific_missing_finding_ids(self):
        class BadReport(FixtureBackend):
            def complete(self, role, messages, payload):
                reply = super().complete(role, messages, payload)
                if role == 'deployment':
                    reply.value['hypotheses'] = [{'root_cause': 'slow_query', 'confidence': .6, 'rationale': 'fixture', 'evidence_ids': ['D2']}]
                    reply.value['findings'] = [f for f in reply.value['findings'] if f['evidence_ids'] != ['D2']]
                return reply
        with self.assertRaises(RunFailed) as exc: self.execute(BadReport())
        a = self.analyze(exc.exception.run_dir)
        self.assertEqual(a['primary_break'], 'report_contract_violation')
        self.assertEqual(a['findings'][0]['hypothesis_ids_missing_from_findings'], ['D2'])


class LensReadbackTests(unittest.TestCase):
    def setUp(self):
        from handoffforge.lens_export import verify_spans
        self.verify = verify_spans
        call = {'call_id': 'r:call:1', 'agent': 'logs', 'requested_model': 'fixture', 'response_model': 'fixture',
                'raw_content': '{"test":true}', 'response_id': 'response-1', 'started_at': '2026-11-26T10:00:00+00:00',
                'ended_at': '2026-11-26T10:00:01+00:00', 'token_usage': {'input_tokens': 10, 'output_tokens': 5}}
        self.records = [{'call': call, 'messages': [{'role': 'user', 'content': 'Actual input'}],
                         'protocol_fingerprint': 'frozen', 'response_format': {'type':'json_object'}, 'message_ids': ['m1']}]
        attrs = {'handoffforge': {'call_id': call['call_id'], 'protocol_fingerprint': 'frozen',
                                'response_format': {'type':'json_object'}, 'message_ids': ['m1'], 'original_usage': call['token_usage']}}
        root = {'operation_name':'invoke_agent','agent_name':'logs','span_id':'parent','trace_id':'t','parent_span_id':'',
                'raw_span_dump':json.dumps({'attributes':attrs})}
        llm = {**root, 'operation_name':'chat','span_id':'child','parent_span_id':'parent','input_messages':self.records[0]['messages'],
               'output_messages':[{'role':'assistant','content':call['raw_content']}], 'response_id':'response-1',
               'request_model':'fixture','response_model':'fixture','started_at':'2026-11-26T10:00:00',
               'ended_at':'2026-11-26T10:00:01','input_tokens':10,'output_tokens':5}
        self.spans=[root,llm]
    def test_complete_remote_pair_matches_exact_local_record(self):
        self.assertEqual(len(self.verify(self.spans,self.records)),1)
    def test_remote_message_mismatch_rejected(self):
        self.spans[1]['input_messages']=[{'role':'user','content':'changed'}]
        with self.assertRaises(ValueError):self.verify(self.spans,self.records)
    def test_remote_usage_mismatch_rejected(self):
        self.spans[1]['output_tokens']=999
        with self.assertRaises(ValueError):self.verify(self.spans,self.records)
    def test_remote_bad_parent_rejected(self):
        self.spans[1]['parent_span_id']='wrong'
        with self.assertRaises(ValueError):self.verify(self.spans,self.records)
    def test_duplicate_remote_spans_rejected(self):
        with self.assertRaises(ValueError):self.verify(self.spans+self.spans,self.records)
    def test_provider_parts_are_normalized(self):
        self.spans[1]['input_messages']=[{'role':'user','content':json.dumps([{'type':'text','content':'Actual input'}])}]
        self.assertEqual(len(self.verify(self.spans,self.records)),1)


if __name__ == "__main__": unittest.main()
