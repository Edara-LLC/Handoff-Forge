"""Initialize receipt paths before reusing the frozen readback-first outbox."""
from prototype.telemetry import outbox as prior_outbox, projection as prior_projection
from . import engine, experience

projection = engine.isolated(prior_projection,'prototype.telemetry._incident_projection')
projection.experiment = engine
projection.memory = experience
outbox = engine.isolated(prior_outbox,'prototype.telemetry._incident_outbox')
outbox.sealed_groups = projection.sealed_groups
original_process = outbox.process


def process(path,key):
    job = outbox.read_job(path)
    if job['status']=='verified':
        return original_process(path,key)
    root = path.parent.parent
    try:
        for name in ('receipts','transport-receipts'):
            (root/name).mkdir(parents=True,exist_ok=True)
    except OSError as error:
        detail = str(error).replace(key,'[REDACTED]')[:200]
        classification = 'ambiguous_remote_write' if job['submission_possible'] else 'proven_pre_dispatch'
        job['failure_classification'] = classification
        outbox.move(path,job,'failed',f'{classification}: could not prepare receipt directories: {detail}')
        return 'failed'
    result = original_process(path,key)
    if result=='failed':
        job = outbox.read_job(path)
        classification = 'ambiguous_remote_write' if job['submission_possible'] else 'proven_pre_dispatch'
        job['failure_classification'] = classification
        outbox.move(path,job,'failed',classification)
    return result


outbox.process = process
