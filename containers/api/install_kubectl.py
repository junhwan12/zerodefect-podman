import hashlib
import os
import platform
from pathlib import Path
from urllib.request import urlopen

version = os.environ["KUBECTL_VERSION"]
arch = {"x86_64": "amd64", "aarch64": "arm64"}[platform.machine()]
base = f"https://dl.k8s.io/release/{version}/bin/linux/{arch}/kubectl"

def download(url):
    with urlopen(url, timeout=120) as response:
        return response.read()

data = download(base)
expected = download(base + ".sha256").decode().strip()

if hashlib.sha256(data).hexdigest() != expected:
    raise SystemExit("kubectl checksum mismatch")

target = Path("/usr/local/bin/kubectl")
target.write_bytes(data)
target.chmod(0o755)
print("kubectl checksum verified:", version, arch)
