"""Fetch only the pinned assets required by the chosen demo, or import local copies."""
import argparse
import hashlib
from pathlib import Path
import tempfile
from urllib.request import Request, urlopen

DEST = Path(__file__).resolve().parent / 'lora' / 'model'
REPO = 'HuggingFaceTB/SmolLM2-135M-Instruct'
REV = '12fd25f77366fa6b3b4b768ec3050bf629380bac'
FILES = {
    'tokenizer.json': (2104556, '9ca9acddb6525a194ec8ac7a87f24fbba7232a9a15ffa1af0c1224fcd888e47c'),
    'config.json': (861, '8eb740e8bbe4cff95ea7b4588d17a2432deb16e8075bc5828ff7ba9be94d982a'),
    'model.safetensors': (269060552, '5af571cbf074e6d21a03528d2330792e532ca608f24ac70a143f6b369968ab8c'),
}


def verify(path, size, expected):
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() == expected


def prepare(name, folder, offline):
    size, expected = FILES[name]
    path = DEST / name
    if verify(path, size, expected):
        print('Verified', name)
        return
    if path.exists():
        raise ValueError(f'{name} differs from pinned revision. Move it aside before retrying.')
    if not folder and offline:
        raise FileNotFoundError(f'Missing {name}. Supply --from-dir or omit --offline.')
    src = ((folder / name).open('rb') if folder else
           urlopen(Request(f'https://huggingface.co/{REPO}/resolve/{REV}/{name}',
                           headers={'User-Agent': 'SkillLab/1.0'}), timeout=90))
    temp = None
    try:
        with src, tempfile.NamedTemporaryFile(dir=DEST, delete=False) as dst:
            temp = Path(dst.name)
            while chunk := src.read(1024 * 1024):
                if dst.tell() + len(chunk) > size:
                    raise ValueError(f'Oversize response for {name}')
                dst.write(chunk)
        if not verify(temp, size, expected):
            raise ValueError(f'Checksum or length mismatch on {name}. Try the official snapshot again.')
        temp.replace(path)
        print('Installed', name)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lora', action='store_true', help='also prepare config and base weights')
    parser.add_argument('--offline', action='store_true', help='never access the network')
    parser.add_argument('--from-dir', type=Path, help='local snapshot directory, no network')
    opts = parser.parse_args()
    DEST.mkdir(parents=True, exist_ok=True)
    for name in FILES if opts.lora else ['tokenizer.json']:
        prepare(name, opts.from_dir, opts.offline)


if __name__ == '__main__':
    main()
