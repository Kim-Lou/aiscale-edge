"""Durable identity for one physical load cycle, independent of UI/process lifetime."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import uuid


class CycleNeedsRecovery(RuntimeError):
    pass


class CycleJournal:
    def __init__(self, data):
        self.root = data / 'current-cycle'
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.root / 'state.json'
        self.metadata = self.root / 'metadata.json'
        self.photo = self.root / 'capture.jpg'

    @contextmanager
    def locked(self):
        fd = os.open(self.root / 'lock', os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, 'w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield

    def atomic(self, path, data):
        temporary = path.with_suffix(path.suffix + '.new')
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(self.root, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def read(self):
        if not self.path.exists():
            return {'state': 'idle'}
        state = json.loads(self.path.read_text())
        if not isinstance(state, dict) or state.get('state') not in {'idle', 'active', 'prepared', 'saved'}:
            raise CycleNeedsRecovery('Invalid cycle journal; inspection required')
        if state['state'] != 'idle':
            try:
                if str(uuid.UUID(state['event_id'])) != state['event_id']:
                    raise ValueError('non-canonical event ID')
            except (KeyError, ValueError, TypeError, AttributeError) as error:
                raise CycleNeedsRecovery('Invalid cycle event ID') from error
        return state

    def write(self, state):
        self.atomic(self.path, json.dumps(state, sort_keys=True).encode())

    def begin(self):
        state = self.read()
        if state['state'] == 'idle':
            state = {'state': 'active', 'event_id': str(uuid.uuid4())}
            self.write(state)
        return state

    def prepare(self, event, photo):
        # Data reaches durable storage before the journal can describe it as prepared.
        self.atomic(self.photo, photo)
        self.atomic(self.metadata, json.dumps(event, ensure_ascii=False).encode())
        self.write({'state': 'prepared', 'event_id': event['event_id']})

    def clear(self):
        # Retain last staging bytes; only this state determines whether they are current.
        self.write({'state': 'idle'})
