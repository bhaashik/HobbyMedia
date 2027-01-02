"""Download and hash-check only the public separation model, never music."""
import argparse
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen

from hobby_media.separation import MODEL_NAME, MODEL_URL, MODEL_SHA256
from hobby_media.timeline import sha256_file

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory",type=Path)
    a=p.parse_args()
    a.directory.mkdir(parents=True,exist_ok=True)
    dest=a.directory/MODEL_NAME
    if dest.is_file() and sha256_file(dest)==MODEL_SHA256:
        print("Already verified:",dest)
        return
    with tempfile.NamedTemporaryFile(dir=a.directory,delete=False) as f:
        temp=Path(f.name)
        try:
            with urlopen(MODEL_URL,timeout=120) as res:
                shutil.copyfileobj(res,f)
            f.flush()
            if sha256_file(temp)!=MODEL_SHA256:
                raise RuntimeError("Model hash mismatch")
            temp.replace(dest)
        finally:
            temp.unlink(missing_ok=True)
    print("Verified:",dest)

if __name__=="__main__":
    main()
