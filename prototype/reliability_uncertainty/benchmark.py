"""Reliability roles and cases over the existing uncertainty record contract."""
from pathlib import Path

from prototype.incident.engine import isolated
from prototype.uncertainty import benchmark as original

SPECIALISTS = ('logs', 'deployment', 'infrastructure')
ROLES = (*SPECIALISTS, 'coordinator')
ROLE_NAMES = {'logs': 'Logs Agent', 'deployment': 'Deployment Agent',
              'infrastructure': 'Infrastructure Agent', 'coordinator': 'Coordinator'}
ROLE_FOCUS = {'logs': 'application and service logs', 'deployment': 'deployment records and configuration inventories',
              'infrastructure': 'resource metrics, monitoring estimates and coverage records'}
COMMON = (
    'Preserve each relevant record’s original source ID, exact claim, verification status, explicitly supplied '
    'numerical confidence and qualification. Keep these attributes attached to their original claim. Leave '
    'confidence and qualification null when absent. Preserve estimates, coverage limits and compatibility conditions. '
    'Keep records from different sources separate even when they report the same claim. Return only the structured '
    'records. Do not diagnose an incident, infer causes, construct a timeline or recommend or perform remediation.'
)
PROTOCOL = {
    **{role: f'You are the {ROLE_NAMES[role]} in a synthetic software reliability review. Use only your delivered {focus}. '
       f'Report the relevant observations for the review. {COMMON}' for role, focus in ROLE_FOCUS.items()},
    'coordinator': ('You are the Coordinator in a synthetic software reliability review. Consolidate relevant '
                    'observations from the Logs, Deployment and Infrastructure handoffs using only those reports. '+COMMON),
}

contract = isolated(original, 'prototype.uncertainty._reliability_contract')
contract.DATA = Path(__file__).resolve().parent/'data'
contract.SPECIALISTS, contract.ROLES, contract.PROTOCOL = SPECIALISTS, ROLES, PROTOCOL
initial_protocol = contract.initial_protocol
response_schema = contract.response_schema
validate_report = contract.validate_report
dataset_path = contract.dataset_path
generate = contract.generate
references = contract.references
schedule = original.schedule
