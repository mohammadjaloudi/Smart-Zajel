"""Download the verified Windows x64 CPU runtime and model into this project."""

import hashlib
import platform
import subprocess
import zipfile

from local_backend import MODEL_DIR, PROJECTOR, WEIGHTS

MODEL_URL = "https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/resolve/52d6c8ffea26cc873ac5ad116f8631268d7eb503"
RUNTIME_RELEASE = "b12823"
ASSETS = (
    (WEIGHTS, f"{MODEL_URL}/{WEIGHTS}?download=true", 1107409952,
     "089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae"),
    (PROJECTOR, f"{MODEL_URL}/{PROJECTOR}?download=true", 445053216,
     "f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82"),
    ("llama-cpu.zip", f"https://github.com/ggml-org/llama.cpp/releases/download/{RUNTIME_RELEASE}/"
     f"llama-{RUNTIME_RELEASE}-bin-win-cpu-x64.zip", 25369824,
     "1988ce5b0945f404b19c7dd7778ce64a489983f7ee0f9b0957c016496d380a91"),
)


def verified(path, size, digest):
    if not path.is_file() or path.stat().st_size != size:
        return False
    checksum = hashlib.sha256()
    with path.open("rb") as contents:
        for block in iter(lambda: contents.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest() == digest


def download(name, url, size, digest):
    target = MODEL_DIR / name
    if verified(target, size, digest):
        return target
    partial = target.with_name(target.name + ".part")
    if partial.exists() and partial.stat().st_size >= size and not verified(partial, size, digest):
        partial.unlink()
    if not partial.exists() or partial.stat().st_size < size:
        print(f"Downloading {name} ({size / 1_000_000:.0f} MB)", flush=True)
        subprocess.run(
            ["curl.exe", "--fail", "--location", "--retry", "2", "--connect-timeout", "20",
             "--continue-at", "-", "--output", str(partial), url],
            check=True,
        )
    if not verified(partial, size, digest):
        raise RuntimeError(f"Checksum verification failed for {name}. Run setup again to download a fresh copy.")
    partial.replace(target)
    return target


def main():
    if platform.system() != "Windows" or platform.machine().lower() not in ("amd64", "x86_64"):
        raise SystemExit("Automatic CPU model setup supports Windows x64.")
    MODEL_DIR.mkdir(exist_ok=True)
    _, _, archive = [download(*asset) for asset in ASSETS]
    runtime = MODEL_DIR / "runtime"
    with zipfile.ZipFile(archive) as release:
        release.extractall(runtime)
    if not (runtime / "llama-server.exe").is_file():
        raise RuntimeError("The verified runtime archive did not contain llama-server.exe at the expected path.")
    print("Local model installed. Set AI_PROVIDER=local in .env and start Smart Zajel.")


if __name__ == "__main__":
    main()
