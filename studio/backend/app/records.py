"""Read-only projections of public development records. No runtime imports or writes."""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re
from threading import Lock

ROLES = ("logs", "deployment", "database", "coordinator")
CHANNELS = {"logs": "logs", "deployment": "deployments", "database": "database_metrics"}
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,110}$")
SENSITIVE = re.compile(r"^(?:authorization|proxy-authorization|headers|api[_-]?key|.*api[_-]?key|access[_-]?token|refresh[_-]?token|password|secret|credentials|private[_-]?key)$", re.I)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def evidence_ids(value):
    return sorted({eid for item in value.get("findings", []) if isinstance(item, dict)
                   for eid in item.get("evidence_ids", []) if isinstance(eid, str)}) if isinstance(value, dict) else []


class Records:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.runs = (self.root / "runs").resolve()
        self.review = (self.root / "review").resolve()
        self._secrets = []
        # Used only to redact literal secret occurrences in historical free text.
        env = self.root / ".env"
        if env.is_file():
            for line in env.read_text(encoding="utf-8-sig").splitlines():
                if "=" not in line or line.lstrip().startswith("#"): continue
                key, value = line.split("=", 1)
                value = value.strip().strip("\"'")
                if SENSITIVE.fullmatch(key.strip()) and len(value) >= 8: self._secrets.append(value)
        self.public_cases = []
        for name in ("data/incidents.json", "data/communication_incidents.json", "data/milestone2/development/incidents.json"):
            path = self.root / name
            if path.is_file():
                data = self.read(path, self.root / "data")
                self.public_cases += data if isinstance(data, list) else data.get("cases", [])
        selection = self.optional(self.runs / "milestone3/second-live-interface-v1_1-20261127/selection.json")
        self.selected_fingerprint = selection.get("protocol_fingerprint") if selection.get("selected") == "V1" else None
        self._index = None
        self._index_lock = Lock()
        self.warnings = []
        self._run_cache = {}
        self._experiments = None

    def sanitize(self, value):
        if isinstance(value, dict):
            return {key: "[REDACTED]" if SENSITIVE.fullmatch(key) else self.sanitize(item) for key, item in value.items()}
        if isinstance(value, list): return [self.sanitize(item) for item in value]
        if isinstance(value, str):
            for secret in self._secrets: value = value.replace(secret, "[REDACTED]")
            value = re.sub(r"(?i)\bBearer\s+[^\s\"',}]+", "Bearer [REDACTED]", value)
            if value.lstrip().startswith(("{","[")):
                try:
                    parsed=json.loads(value); cleaned=self.sanitize(parsed)
                    if parsed!=cleaned:value=json.dumps(cleaned,ensure_ascii=False)
                except (ValueError,TypeError):pass
            return value.replace(str(self.root), "[workspace]")
        if isinstance(value, float) and not math.isfinite(value): return None
        return value

    def read(self, path, base=None):
        path = Path(path).resolve()
        base = (base or self.runs).resolve()
        if not path.is_relative_to(base) or path.suffix not in {".json", ".jsonl", ".diff"}:
            raise ValueError("Record outside allowlisted directory")
        if not path.is_file() or path.stat().st_size > 12_000_000: raise ValueError("Record unavailable or too large")
        raw = path.read_text(encoding="utf-8-sig")
        if path.suffix == ".jsonl": return [json.loads(line) for line in raw.splitlines() if line.strip()]
        if path.suffix == ".diff": return raw
        return json.loads(raw)

    def optional(self, path, base=None):
        try: return self.read(path, base)
        except (OSError, ValueError, TypeError): return {}

    def discover(self):
        # Publish one complete registry. FastAPI's synchronous routes can arrive
        # concurrently on a cold process; no caller may iterate a partial dict.
        with self._index_lock:
            if self._index is None: self._index = self._discover()
            return self._index

    def _discover(self):
        index = {}
        for meta in sorted(self.runs.rglob("metadata.json")):
            directory = meta.parent.resolve()
            if not directory.is_relative_to(self.runs) or not (directory / "trace.jsonl").is_file(): continue
            try:
                m = self.read(meta)
                case = self.read(directory / "incident.json")
                if not any(case == public for public in self.public_cases):
                    self.warnings.append("A non-public or unknown scenario was excluded."); continue
                rid = m.get("run_id")
                if not isinstance(rid, str) or not SAFE_ID.fullmatch(rid): continue
                key = rid if rid not in index else rid+"_"+hashlib.sha256(str(directory).encode()).hexdigest()[:8]
                index[key] = directory
            except (OSError, ValueError, TypeError): self.warnings.append("An unreadable record was excluded.")
        return index

    def directory(self, run_id):
        if not SAFE_ID.fullmatch(run_id): raise ValueError("Invalid run identifier")
        directory = self.discover().get(run_id)
        if not directory: raise KeyError("Unknown run")
        if not directory.resolve().is_relative_to(self.runs): raise ValueError("Record path escaped workspace")
        return directory

    def run(self, run_id):
        if run_id in self._run_cache: return deepcopy(self._run_cache[run_id])
        d = self.directory(run_id)
        meta, case = self.read(d / "metadata.json"), self.read(d / "incident.json")
        state = self.optional(d / "state.json")
        trace = self.read(d / "trace.jsonl")
        issues = []
        seq = [e.get("sequence") for e in trace]
        if seq != list(range(1, len(trace)+1)): issues.append("Trace sequence has a gap or a duplicate; file order is preserved.")
        if any(e.get("run_id", meta["run_id"]) != meta["run_id"] for e in trace): raise ValueError("Trace identity mismatch")
        result = self.optional(d / "result.json")
        committed = state.get("status") in {"completed", "failed"} and state.get("run_id") == meta["run_id"]
        status = state["status"] if committed else "incomplete"
        if not committed: issues.append("No authoritative terminal state. Outputs are not proof of completion.")
        cutoff = next((i for i,e in enumerate(trace) if e.get("event") == "run_failed"), len(trace)-1)
        if status == "failed" and cutoff < len(trace)-1:
            issues.append("Events after recorded failure excluded from replay.")
            trace = trace[:cutoff+1]
        agents = {r: {"role": r, "input": None, "input_index": None, "output": None, "output_index": None,
                  "request": None, "request_index": None, "response": None, "response_index": None,
                  "handoff": None, "handoff_index": None, "validation": "unknown", "failure": None,
                  "received_ids": [], "tokens": None, "seconds": None} for r in ROLES}
        events, handoffs = [], []
        labels = {"run_started":"Investigation opened", "task_assigned":"Authorized evidence assigned", "model_request":"Recorded model request", "model_response":"Recorded model response", "model_call_failed":"Model call failed", "handoff":"Specialist report delivered", "diagnosis_delivered":"Final diagnosis delivered", "run_failed":"Investigation stopped", "run_outputs_ready":"Outputs saved"}
        for index, event in enumerate(trace):
            kind, payload = event.get("event"), event.get("payload", {})
            sender, recipient = event.get("sender"), event.get("recipient")
            role = recipient if kind in {"task_assigned", "model_request"} else sender if sender in ROLES else None
            node = "incident-input" if kind == "run_started" else "final-output" if kind == "diagnosis_delivered" else role
            edge = f"{role}-coordinator" if kind == "handoff" else f"incident-{role}" if kind == "task_assigned" else "coordinator-final" if kind == "diagnosis_delivered" else None
            events.append({"index":index, "sequence":event.get("sequence"), "event_id":event.get("event_id"),
                "timestamp":event.get("timestamp"), "kind":kind, "label":labels.get(kind,kind), "role":role,
                "node_id":node, "edge_id":edge, "sender":sender, "recipient":recipient,
                "call_id":event.get("call_id"), "message_id":event.get("message_id"), "payload":payload})
            if role in agents:
                a = agents[role]
                if kind == "task_assigned": a.update(input=payload, input_index=index)
                if kind == "model_request":
                    a.update(request=payload.get("messages"), request_index=index)
                    try: data = json.loads(next(m["content"] for m in payload["messages"] if m.get("role") == "user"))
                    except (KeyError, StopIteration, ValueError, TypeError): data = None
                    a.update(input=data, input_index=index)
                    if role == "coordinator" and isinstance(data, dict):
                        reports = data.get("reports", [])
                        a["received_ids"] = sorted({eid for report in reports for eid in evidence_ids(report)})
                        if reports != handoffs: issues.append("Coordinator input differs from earlier handoff payloads; receipt and dispatch are shown separately.")
                if kind in {"model_response", "model_call_failed"}:
                    valid = payload.get("outcome") == "completed"
                    validation = "accepted" if valid else "rejected" if payload.get("failure_category") in {"validation","parsing"} else "unknown"
                    a.update(output=payload.get("value"), output_index=index, response=payload, response_index=index,
                             validation=validation, failure=payload.get("error"), tokens=payload.get("token_usage",{}).get("total_tokens"), seconds=number(payload.get("seconds")))
                    # Old trace schema omitted validation outcomes; do not invent one.
                if kind == "handoff":
                    if a["validation"] == "rejected": issues.append("Rejected response has a later handoff; record inconsistency is exposed.")
                    a.update(handoff=payload, handoff_index=index)
                    handoffs.append(payload)
        terminal = next((e for e in events if e["kind"] == "diagnosis_delivered"), None)
        final = terminal["payload"] if terminal and status == "completed" else None
        final_index = terminal["index"] if final is not None else None
        if final is None and status == "completed": issues.append("Terminal state says completed, but trace does not prove final diagnosis delivery.")
        accounting = state.get("accounting", {})
        usage = accounting.get("token_usage", {})
        total = number(usage.get("total_tokens"))
        seconds = number(result.get("seconds")) if status == "completed" else number(accounting.get("call_seconds"))
        trails = []
        for role, channel in CHANNELS.items():
            a = agents[role]
            for source in case.get(channel, []):
                eid = source.get("id")
                findings = [f for f in (a["output"] or {}).get("findings", []) if eid in f.get("evidence_ids", [])]
                delivered = a["handoff"] is not None and eid in evidence_ids(a["handoff"]) and a["validation"] != "rejected"
                trails.append({"id":eid,"owner":role,"source":source,"findings":findings,
                    "source_index":a["input_index"],"finding_index":a["output_index"],"handoff_index":a["handoff_index"],
                    "delivered":delivered,"received":eid in agents["coordinator"]["received_ids"],
                    "cited":eid in (final or {}).get("evidence_ids",[]),"final_index":final_index})
        value = {"id":run_id,"run_id":meta["run_id"],"case_id":meta.get("case_id"),"summary":case.get("summary"),
            "backend":meta.get("backend"),"model":meta.get("model"),"real_model":meta.get("backend")=="coreweave",
            "protocol_fingerprint":meta.get("protocol_fingerprint"),"protocol_version":meta.get("protocol_version"),
            "is_selected_protocol":bool(self.selected_fingerprint and meta.get("protocol_fingerprint")==self.selected_fingerprint),
            "started_at":meta.get("started_at"),"ended_at":state.get("ended_at"),"status":status,"terminal_authority":"state.json" if committed else "unavailable",
            "source_path":d.relative_to(self.root).as_posix(),"error":state.get("error"),"failure_category":state.get("failure_category"),
            "agents":agents,"events":events,"evidence":trails,"final":final,"final_index":final_index,
            "tokens":total,"seconds":seconds,"seconds_basis":"recorded wall time" if status=="completed" else "recorded call sum",
            "completed_agents":sum(a["validation"]=="accepted" for a in agents.values()),"handoff_count":len(handoffs),"warnings":issues}
        reviewed=self.optional(self.review/"milestone5-live-20261128/HUMAN_REVIEW_DRAFT.json",self.review).get("rubric_reviews",{}).get(meta["run_id"])
        value['semantic_review'] = {"reviewer":reviewed.get('reviewer'),"confirmed":False,
            "criteria":[{"id":key,"verdict":row.get('verdict'),"output_quotes":row.get('output_quotes',[])} for key,row in reviewed.get('criteria',{}).items()],
            "findings":[{key:row.get(key) for key in ['category','stage','output_quotes']} for row in reviewed.get('failures',[])]} if reviewed else None
        value = self.sanitize(value)
        self._run_cache[run_id] = value
        return deepcopy(value)

    def run_list(self):
        rows = []
        for rid in self.discover():
            try:
                r = self.run(rid)
                rows.append({k:r[k] for k in ("id","run_id","case_id","summary","backend","model","real_model","protocol_fingerprint","protocol_version","is_selected_protocol","started_at","status","tokens","seconds","completed_agents","handoff_count","failure_category")}|{"root_cause":(r["final"] or {}).get("root_cause")})
            except (OSError,ValueError,TypeError,KeyError): self.warnings.append("A malformed run was excluded from listing.")
        return sorted(rows, key=lambda r:r.get("started_at") or "", reverse=True)

    def experiments(self):
        if self._experiments is not None: return deepcopy(self._experiments)
        items = []
        for manifest in sorted(self.runs.rglob("manifest.json")):
            d = manifest.parent
            if not (d / "experiment.json").is_file() or not (d / "frozen.json").is_file(): continue
            try:
                m,j,f = self.read(manifest), self.read(d/"experiment.json"), self.read(d/"frozen.json")
                c = self.optional(d/"candidate.json");call = self.optional(d/"proposal-call.json");selection=self.optional(d/"selection.json")
                proposal = c.get("proposal") or call.get("value")
                fp = c.get("protocol_fingerprint")
                owner = {}
                if fp:
                    for path in (self.review/"owner-dispositions").glob("*.json"):
                        value=self.optional(path,self.review)
                        if value.get("candidate_binding",{}).get("candidate_protocol_fingerprint")==fp:owner=value
                plan=f.get("plan",{});eval_=self.optional(d/"evaluation.json")
                roles=c.get("changed_roles",[])
                parent=f.get("harness",{}).get("prompts",{})
                changed=c.get("harness",{}).get("prompts",{})
                items.append({"id":d.name,"version":f.get("optimizer_version") or m.get("version"),"source_path":d.relative_to(self.root).as_posix(),
                    "frozen_fingerprint":m.get("frozen_fingerprint"),"candidate_fingerprint":fp,
                    "phase_a":j.get("phase_a") or j.get("status"),"phase_b":j.get("phase_b"),
                    "attempt_count":len(j.get("attempts",[])),"trials_count":len(j.get("trials",[])),
                    "candidate":bool(c),"proposal":proposal,"proposal_outcome":call.get("outcome"),"proposal_error":call.get("error"),
                    "changed_roles":roles,"instructions":[{"role":role,"before":parent.get(role),"after":changed.get(role)} for role in roles],
                    "diff":self.optional(d/"protocol.diff"),"selected":selection.get("selected"),"objective_gate":selection.get("objective_gate"),
                    "formal_review_recorded":(d/"purpose-review.json").is_file(),"owner_disposition":owner.get("decision"),
                    "independent_review_attested":False,"budget":plan.get("budget"),"comparison":eval_.get("comparison"),
                    "offline_tests":f.get("test_receipt",{}).get("test_count"),"created_at":m.get("created_at"),
                    "simulated": j.get('simulated') is True or f.get('execution_kind')=='mock',
                    "structural_status":"Passed" if c else "Rejected" if call.get('error') else "Not run"})
            except (OSError,ValueError,KeyError,TypeError): self.warnings.append("An unsupported experiment was excluded.")
        self._experiments = self.sanitize(items)
        return deepcopy(self._experiments)

    def protocols(self):
        by_fp = {}
        for r in self.run_list():
            fp=r['protocol_fingerprint']
            if fp and fp not in by_fp:by_fp[fp]={"fingerprint":fp,"selected":r['is_selected_protocol'],"version":r['protocol_version'],"runs":0,"experiment":None,"changed_roles":[],"status":"Historical recorded protocol"}
            if fp:by_fp[fp]['runs']+=1
        for x in self.experiments():
            fp=x['candidate_fingerprint']
            if fp:
                row=by_fp.setdefault(fp,{"fingerprint":fp,"selected":False,"version":None,"runs":0})
                row.update(experiment=x['id'],changed_roles=x['changed_roles'],status="Owner: not advancing" if x['owner_disposition'] else x['phase_a'],trial_count=x['trials_count'])
        return list(by_fp.values())

    def overview(self):
        rows=self.run_list();exps=self.experiments()
        recommended=next((r for r in rows if r['run_id']=='20261129T035159Z-96d9c695ed5b' and r['status']=='completed' and r['is_selected_protocol']),None)
        if recommended is None:recommended=next((r for r in rows if r['status']=='completed' and r['real_model'] and r['is_selected_protocol']),None)
        failed=next((r for r in rows if r['status']=='failed' and r['real_model'] and r['is_selected_protocol']),None)
        return {"application":"HandoffForge Studio","mode":"Recorded Replay — No AI Calls","selected_protocol":"V1" if self.selected_fingerprint else "Unavailable",
                "selected_fingerprint":self.selected_fingerprint,"run_count":len(rows),"real_run_count":sum(r['real_model'] for r in rows),
                "completed_count":sum(r['status']=='completed' for r in rows),"prepared_experiments":sum(x['phase_a']=='not_started' for x in exps),
                "latest_recorded_execution":next((r['started_at'] for r in rows if r['real_model']),None),
                "recommended_run":recommended['id'] if recommended else None,"failed_demo_run":failed['id'] if failed else None,
                "experiment_demo":"proposer-v31-20261129","warnings":sorted(set(self.warnings)),"no_inference":True}
