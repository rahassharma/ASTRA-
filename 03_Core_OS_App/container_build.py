"""Opt-in, one-shot network-isolated Docker compilation for managed UNO builds.

Requires a trusted locally built image specified by immutable sha256 image ID.
The host and Docker daemon remain trusted; Docker is not a VM/security boundary.
"""
import json
import os
import re
import secrets
import signal
import subprocess
import threading

MAX_IMAGE = 0x40000 - 0x4000


def build_one(**kwargs):
    image = os.getenv('ASTRA_WORKER_IMAGE', '')
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', image):
        raise ValueError('Configure a reviewed local worker image by immutable sha256 ID.')
    expected = {'device','token','ssid','password','version','ca_pem','source_sha256','bundle_sha256','ping_host','timeout'}
    if not expected <= set(kwargs) or set(kwargs)-expected-{'source_b64','header_overrides'} or type(kwargs['timeout']) is not int or not 1 <= kwargs['timeout'] <= 1800:
        raise ValueError('Invalid isolated worker request.')
    request=json.dumps(kwargs,ensure_ascii=True,separators=(',',':')).encode()
    if len(request)>720000:
        raise ValueError('Invalid isolated worker request.')
    name='astra-build-'+secrets.token_hex(16)
    cmd=['docker','run','--rm','--interactive','--name',name,'--pull=never',
         '--network=none','--read-only','--user=65532:65532','--cap-drop=ALL','--security-opt=no-new-privileges',
         '--pids-limit=128','--memory=1024m','--cpus=1',
         '--tmpfs','/tmp:rw,nosuid,nodev,size=512m,mode=1777',image]
    try:
        proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              start_new_session=True)
    except OSError:
        raise RuntimeError('Isolated worker could not start.') from None
    # Bound captured firmware in RAM. A compromised worker cannot exhaust host
    # memory by flooding stdout. Neither the request nor output is written to disk.
    output=bytearray()
    def read_output():
        try:
            while True:
                chunk=proc.stdout.read(min(65536, MAX_IMAGE+1-len(output)))
                if not chunk: break
                output.extend(chunk)
                if len(output)>MAX_IMAGE:
                    try: os.killpg(proc.pid,signal.SIGKILL)
                    except ProcessLookupError: pass
                    break
        finally:
            proc.stdout.close()
    def write_input():
        try:
            proc.stdin.write(request)
        except (BrokenPipeError, OSError):
            pass
        finally:
            try: proc.stdin.close()
            except (BrokenPipeError, OSError): pass
    reader=threading.Thread(target=read_output,daemon=True)
    writer=threading.Thread(target=write_input,daemon=True)
    reader.start();writer.start()
    timed_out=False
    try:
        proc.wait(timeout=kwargs['timeout']+30)
    except subprocess.TimeoutExpired:
        timed_out=True
        try: os.killpg(proc.pid,signal.SIGKILL)
        except ProcessLookupError: pass
        proc.wait()
    finally:
        # On timeout/disconnect, kill any container Docker has not already removed.
        try:
            subprocess.run(['docker','rm','--force',name],stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15,check=False)
        except (OSError,subprocess.TimeoutExpired):
            pass
        reader.join(15); writer.join(15)
    if timed_out:
        raise RuntimeError('Isolated worker timed out.')
    if reader.is_alive() or writer.is_alive():
        raise RuntimeError('Isolated worker did not close its streams.')
    output=bytes(output)
    if proc.returncode != 0 or not 64<=len(output)<=MAX_IMAGE:
        raise RuntimeError('Isolated worker failed.')
    sp=int.from_bytes(output[:4],'little');entry=int.from_bytes(output[4:8],'little')
    if not (0x20000000<sp<=0x20008000 and sp%4==0 and entry&1 and 0x4001<=entry<0x4000+len(output)):
        raise RuntimeError('Isolated worker returned an invalid application BIN.')
    return output
