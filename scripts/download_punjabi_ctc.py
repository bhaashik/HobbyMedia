"""Download and verify the pinned public CTC checkpoint (no user audio)."""
import argparse
from pathlib import Path
from urllib.request import urlopen
import shutil
import tempfile

from hobby_media.ctc import MODEL_ID, MODEL_REVISION, MODEL_FILES, sha256_file, verify_model

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory',type=Path)
    a=p.parse_args()
    a.directory.mkdir(parents=True,exist_ok=True)
    for name,(remote,sha) in MODEL_FILES.items():
        dest=a.directory/name
        if dest.exists() and sha256_file(dest)==sha:
            print('Already verified:',dest); continue
        url=f'https://huggingface.co/{MODEL_ID}/resolve/{MODEL_REVISION}/{remote}'
        print('Downloading:',name,flush=True)
        with tempfile.NamedTemporaryFile(dir=a.directory,delete=False) as f:
            tmp=Path(f.name)
            try:
                with urlopen(url,timeout=120) as r:
                    shutil.copyfileobj(r,f)
                f.flush()
                if sha256_file(tmp)!=sha:
                    raise RuntimeError(f'Hash mismatch: {name}')
                tmp.replace(dest)
            finally:
                if tmp.exists(): tmp.unlink()
    verify_model(a.directory)
    print('All model files verified.')
if __name__=='__main__':main()
