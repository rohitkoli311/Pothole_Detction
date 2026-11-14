import sys
import os
import re
import time
import subprocess
import urllib.request
import signal
from pathlib import Path

# Force unbuffered output so print displays immediately
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)

ROOT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = ROOT_DIR / "backend"
VENV_PYTHON = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"
if not VENV_PYTHON.exists():
    VENV_PYTHON = Path(sys.executable)

CLOUDFLARED = ROOT_DIR / "cloudflared.exe"
LINK_FILE = ROOT_DIR / "mobile_link.txt"

def is_backend_alive():
    try:
        req = urllib.request.Request("http://127.0.0.1:5000/health")
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False

def copy_to_clipboard(text):
    try:
        proc = subprocess.Popen(['clip'], stdin=subprocess.PIPE, shell=True)
        proc.communicate(input=text.encode('utf-8'))
        return True
    except Exception:
        return False

def main():
    print("\n========================================================", flush=True)
    print("      🚀 PotholeAI Mobile Server Launcher", flush=True)
    print("========================================================\n", flush=True)

    started_backend = False
    backend_proc = None

    # 1. Ensure backend is running
    if is_backend_alive():
        print("✓ Backend server is already running on port 5000.", flush=True)
    else:
        print("Starting backend server (Flask + AI Detector)...", flush=True)
        backend_proc = subprocess.Popen(
            [str(VENV_PYTHON), "app.py"],
            cwd=str(BACKEND_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )
        started_backend = True

        # Wait for backend to be ready
        ready = False
        for _ in range(30):
            time.sleep(0.5)
            if is_backend_alive():
                ready = True
                break
        if not ready:
            print("❌ Backend server failed to start on port 5000.", flush=True)
            if backend_proc:
                backend_proc.kill()
            sys.exit(1)
        print("✓ Backend server is ready.", flush=True)

    # 2. Check cloudflared.exe
    if not CLOUDFLARED.exists():
        print(f"❌ cloudflared.exe not found at {CLOUDFLARED}", flush=True)
        if backend_proc:
            backend_proc.kill()
        sys.exit(1)

    # 3. Start Cloudflare Tunnel
    print("Starting Cloudflare secure HTTPS tunnel...", flush=True)
    tunnel_proc = subprocess.Popen(
        [str(CLOUDFLARED), "tunnel", "--url", "http://127.0.0.1:5000"],
        cwd=str(ROOT_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        encoding="utf-8",
        errors="replace"
    )

    tunnel_url = None
    url_pattern = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")

    # Read output to capture the generated URL
    start_time = time.time()
    while time.time() - start_time < 35:
        line = tunnel_proc.stdout.readline()
        if not line:
            if tunnel_proc.poll() is not None:
                break
            time.sleep(0.1)
            continue
        
        match = url_pattern.search(line)
        if match:
            tunnel_url = match.group(0)
            break

    if not tunnel_url:
        print("❌ Could not obtain Cloudflare Tunnel URL within 35 seconds.", flush=True)
        tunnel_proc.kill()
        if backend_proc:
            backend_proc.kill()
        sys.exit(1)

    mobile_link = f"{tunnel_url}/index.html"
    dashboard_link = f"{tunnel_url}/dashboard.html"

    # Save to file
    try:
        LINK_FILE.write_text(f"Mobile Link: {mobile_link}\nDashboard: {dashboard_link}\n", encoding="utf-8")
    except Exception:
        pass

    # Copy to clipboard
    copied = copy_to_clipboard(mobile_link)

    print("\n" + "=" * 68, flush=True)
    print("  🎉 POTHOLE AI IS LIVE AND READY FOR MOBILE ACCESS!", flush=True)
    print("=" * 68, flush=True)
    print(f"\n  📱 Mobile App Link:\n     {mobile_link}\n", flush=True)
    if copied:
        print("  📋 LINK COPIED TO CLIPBOARD AUTOMATICALLY!", flush=True)
        print("     (Just press Ctrl+V in WhatsApp Web to send to your phone)\n", flush=True)
    print(f"  🗺️  Live Map & Dashboard:\n     {dashboard_link}\n", flush=True)
    print(f"  💻 Local PC Link:\n     http://127.0.0.1:5000/index.html\n", flush=True)
    print("=" * 68, flush=True)
    print("  Keep this window OPEN while testing on mobile.", flush=True)
    print("  Press Ctrl+C anytime to stop.", flush=True)
    print("=" * 68 + "\n", flush=True)

    def shutdown(sig, frame):
        print("\nStopping services...", flush=True)
        try:
            tunnel_proc.terminate()
        except Exception:
            pass
        if backend_proc:
            try:
                backend_proc.terminate()
            except Exception:
                pass
        print("Shutdown complete. Goodbye!", flush=True)
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, shutdown)

    # Keep running and monitor
    try:
        while True:
            if tunnel_proc.poll() is not None:
                print("\n⚠️ Cloudflare tunnel stopped unexpectedly.", flush=True)
                break
            time.sleep(1)
    except KeyboardInterrupt:
        shutdown(None, None)

if __name__ == "__main__":
    main()
