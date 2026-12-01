"""Optional bounded diagnostic writer; never part of tape commit semantics."""
import json
import queue
import threading
import time
import uuid


# The requests the diagnostic events follow (the listener and this writer
# use the same set).  M1 (12-10): WBAS and FSYN too, to time a write batch
# inside the server (received, completed, sent).
TRACED_COMMANDS = frozenset((b'MNTS', b'RABS', b'WBAS', b'FSYN'))


class RequestEvents:
    def __init__(self, path, capacity=1024, max_bytes=16*1024*1024):
        if not 1 <= capacity <= 65536 or not 4096 <= max_bytes <= 64*1024*1024:
            raise ValueError('Invalid diagnostic bounds')
        self.file = open(path, 'xb')
        self.queue = queue.Queue(capacity)
        self.max_bytes = max_bytes
        self.stream = uuid.uuid4().hex
        self.seq = self.lost = self.writer_lost = self.written = 0
        self.failed = False
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._write, name='etape-events', daemon=True)
        try:
            self.thread.start()
        except Exception:
            self.file.close()
            raise

    def emit(self, frame, event, **detail):
        # Called only by socket-owner thread. No disk or blocking queue call.
        if frame is None or frame.command not in TRACED_COMMANDS:
            return
        self.seq += 1
        if self.failed or self.stop.is_set():
            self.lost += 1
            return
        record = dict(schema='etape-request-event-v1', producer='backend',
            stream=self.stream, seq=self.seq, lost=self.lost+self.writer_lost,
            monotonic_ns=time.monotonic_ns(), session=frame.session.hex().upper(),
            unit=f'{frame.device:04X}', mount=frame.mount, request=frame.request,
            command=frame.command.decode('ascii'), event=event)
        record.update({k: v for k, v in detail.items() if k in {'status', 'bytes', 'error_type'}})
        try:
            self.queue.put_nowait(record)
        except queue.Full:
            self.lost += 1

    def _write(self):
        try:
            while not self.stop.is_set() or not self.queue.empty():
                try:
                    record = self.queue.get(timeout=0.05)
                except queue.Empty:
                    continue
                data = (json.dumps(record, separators=(',', ':'))+'\n').encode()
                if self.failed or self.written + len(data) > self.max_bytes:
                    self.failed = True
                    self.writer_lost += 1
                    continue
                try:
                    self.file.write(data)
                    self.file.flush()
                    self.written += len(data)
                except (OSError, ValueError):
                    self.failed = True
                    self.writer_lost += 1
        finally:
            try:
                self.file.close()
            except OSError:
                self.failed = True

    def stats(self):
        return dict(stream=self.stream, events_attempted=self.seq,
                    lost=self.lost+self.writer_lost, bytes_written=self.written,
                    failed=self.failed, pending=self.queue.qsize(),
                    drained=not self.thread.is_alive())

    def close(self):
        self.stop.set()
        self.thread.join(timeout=1.0)
        return self.stats()
