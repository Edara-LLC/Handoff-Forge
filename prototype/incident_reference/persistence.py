"""Retry transient journal replacements and give observers a separate append-only stream."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep

from handoffforge.protocol import fingerprint
from handoffforge.tracing import utc_now
from prototype.resilient.execution import Transport as ResilientTransport

REPLACE_DELAYS = (0.025, 0.075, 0.225)
SHARING_ERRORS = frozenset({5, 32, 33})
PROGRESS = 'progress.ndjson'


def atomic_write(path, value):
    temporary = None
    try:
        with NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,
                                prefix=path.name+'.',suffix='.tmp',delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        for delay in (*REPLACE_DELAYS,None):
            try:
                temporary.replace(path)
                break
            except OSError as error:
                if delay is None or getattr(error,'winerror',None) not in SHARING_ERRORS:
                    raise
                sleep(delay)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def progress(path):
    """Read complete records without opening any authoritative files."""
    try:
        with (Path(path)/PROGRESS).open('rb') as stream:
            lines = stream.read().splitlines(keepends=True)
    except FileNotFoundError:
        return None
    return next((json.loads(line) for line in reversed(lines) if line.endswith(b'\n')),None)


class Transport(ResilientTransport):
    def call(self,kind,role,messages,payload,response_schema=None):
        try:
            return super().call(kind,role,messages,payload,response_schema)
        except OSError:
            self.halted = 'Could not durably journal the attempt'
            raise

    def persist(self):
        try:
            atomic_write(self.directory/'state.json',self.state)
            atomic_write(self.directory/'state-seal.json',{'fingerprint':fingerprint(self.state)})
        except OSError:
            self.halted = 'Could not persist the journal and seal'
            raise
        last = self.state['attempts'][-1] if self.state['attempts'] else {}
        event = {'at':utc_now(),'state':self.state['status'],'cycle':self.cycle,
                 'reservations':self.state['counts'],'local_attempt_records':len(self.state['attempts']),
                 'sealed_cycles':len(self.state['cycles']),'last_attempt_id':last.get('attempt_id')}
        try:
            with (self.directory/PROGRESS).open('ab') as stream:
                stream.write((json.dumps(event,separators=(',',':'))+'\n').encode())
        except OSError:
            # Monitoring never influences dispatch, scoring, or selection.
            pass
