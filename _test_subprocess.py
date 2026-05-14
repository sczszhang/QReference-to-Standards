"""Test paddle worker subprocess with --force-cpu."""
import subprocess, sys, json, time, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.services.ocr_service import _get_python_executable, _get_paddle_worker_path

python_exe = _get_python_executable()
worker = _get_paddle_worker_path()

print(f"Python: {python_exe}")
print(f"Worker: {worker}")

proc = subprocess.Popen(
    [python_exe, worker, "--gpu-memory-fraction", "0.5", "--force-cpu"],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    text=True, bufsize=1,
)

# Wait for READY with timeout
start = time.time()
timeout = 600
for line in proc.stdout:
    elapsed = time.time() - start
    print(f"[{elapsed:.0f}s] {line.strip()[:100]}")
    if line.strip() == "READY":
        break
    if elapsed > timeout:
        print(f"TIMEOUT: No READY after {timeout}s")
        proc.terminate()
        exit(1)

elapsed = time.time() - start
print(f"READY received at {elapsed:.0f}s. Sending request...")

request = json.dumps({"page_path": "data/page_images/7/1.jpg"}) + "\n"
proc.stdin.write(request)
proc.stdin.flush()

# Wait for response
response = proc.stdout.readline()
if response:
    data = json.loads(response)
    print(f"Response at {time.time()-start:.0f}s:")
    print(f"  page_number: {data.get('page_number')}")
    print(f"  text_blocks: {len(data.get('text_blocks', []))}")
    print(f"  layout: {len(data.get('layout_regions', []))}")
    print(f"  error: {data.get('error')}")
    if not data.get("error"):
        print("SUCCESS!")
else:
    stderr = proc.stderr.read()
    print(f"No response. stderr: {stderr[:500]}")

proc.terminate()
