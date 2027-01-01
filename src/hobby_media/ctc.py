"""Experimental character-CTC forced alignment for supplied Punjabi lyrics.

A Wav2Vec2 CTC ONNX model scores the complete audio, followed by monotone
Viterbi alignment of the supplied text. No silence-derived timestamps are
used by the CTC alignment. Model probabilities are evidence, not calibrated
confidence or proof that a lyric was sung correctly.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import unicodedata

import numpy as np

from .timeline import Cue
from .lyrics import read_groups
from .alignment import duration

MODEL_ID = "XDcobra/wav2vec2-large-xlsr-53-punjabi-ONNX"
MODEL_REVISION = "de54b60baa1879a4db93596cf1b5b3215a291b7a"
MODEL_FILES = {
    "model_int8.onnx": ("onnx/model_int8.onnx", "06cd96375424bc23e148191a3cdb7ee03691ba4c4438cdc8c25e53472bdffab5"),
    "config.json": ("config.json", "cc0c76aa06d02560af65dc1bf2e84385e35dc0bd5d125a7690ab6cc0efb8e4a6"),
    "preprocessor_config.json": ("preprocessor_config.json", "c6d0753c4a9fdc6532a9faffe73a6f795e9b6aae008570745c639e14b40e4b4e"),
    "vocab.json": ("vocab.json", "343e9ae05ea54bb4b74e1da2fdb4c6524cc476bf0c0f0be3619c0c11a6723545"),
}
SAMPLE_RATE = 16000
DEFAULT_CHUNK = 12.0
DEFAULT_CONTEXT = 1.5


def normalize_gurmukhi(text: str, vocab: dict[str, int]) -> str:
    """Normalize for CTC only; the displayed text remains verbatim."""
    text = text.replace("ੴ", "ਇਕ ਓਅੰਕਾਰ")
    text = unicodedata.normalize("NFC", text)
    out = []
    for ch in text:
        if ch.isspace():
            out.append(" ")
        elif ch in vocab:
            out.append(ch)
        elif unicodedata.category(ch).startswith(("P", "Z")):
            out.append(" ")
        elif unicodedata.category(ch) == "Cf":
            continue
        else:
            raise ValueError(f"Unsupported transcript character {ch!r} (U+{ord(ch):04X})")
    result = " ".join("".join(out).split())
    if not result:
        raise ValueError("Empty CTC transcript after normalization")
    return result


def encode_groups(groups, vocab):
    """Insert word delimiters but retain each line's character-token interval."""
    delimiter = vocab["|"]
    tokens, ranges, normalized = [], [], []
    for group in groups:
        line = normalize_gurmukhi(group["gurmukhi"], vocab)
        if tokens:
            tokens.append(delimiter)
        start = len(tokens)
        tokens.extend(delimiter if ch == " " else vocab[ch] for ch in line)
        ranges.append((start, len(tokens)))
        normalized.append(line)
    return tokens, ranges, normalized


def log_softmax(logits):
    x = np.asarray(logits, dtype=np.float64)
    m = x.max(axis=-1, keepdims=True)
    x = x - m
    return (x - np.log(np.exp(x).sum(axis=-1, keepdims=True))).astype(np.float32)


def ctc_viterbi(log_probs, targets, blank):
    """Return one (start frame, exclusive end frame, mean log p) per target.

    The state graph alternates blanks and target symbols. A two-state skip is
    allowed only between different target symbols, as required by CTC.
    """
    emissions = np.asarray(log_probs, dtype=np.float32)
    targets = np.asarray(targets, dtype=np.int64)
    if emissions.ndim != 2 or not len(targets):
        raise ValueError("Expected [frames, symbols] emissions and nonempty targets")
    if not (0 <= blank < emissions.shape[1]) or np.any(targets == blank) or np.any((targets < 0) | (targets >= emissions.shape[1])):
        raise ValueError("Invalid CTC target/blank IDs")
    if emissions.shape[0] < len(targets) + np.sum(targets[1:] == targets[:-1]):
        raise ValueError("Too few audio frames for CTC target sequence")
    labels = np.full(2*len(targets)+1, blank, dtype=np.int64)
    labels[1::2] = targets
    nstates = len(labels)
    skip_allowed = np.zeros(nstates, dtype=bool)
    skip_allowed[2:] = (labels[2:] != blank) & (labels[2:] != labels[:-2])
    scores = np.full(nstates, -np.inf, dtype=np.float32)
    scores[:2] = emissions[0, labels[:2]]
    back = np.zeros((len(emissions), nstates), dtype=np.int8)
    for t in range(1, len(emissions)):
        stay = scores
        step = np.empty_like(scores); step[0] = -np.inf; step[1:] = scores[:-1]
        skip = np.full_like(scores, -np.inf); skip[2:] = scores[:-2]
        skip[~skip_allowed] = -np.inf
        candidates = np.stack((stay, step, skip))
        best = candidates.argmax(axis=0)
        back[t] = best
        scores = candidates[best, np.arange(nstates)] + emissions[t, labels]
    state = nstates-1 if scores[-1] >= scores[-2] else nstates-2
    if not np.isfinite(scores[state]):
        raise ValueError("No finite CTC alignment path")
    path = np.empty(len(emissions), dtype=np.int32)
    for t in range(len(emissions)-1, -1, -1):
        path[t] = state
        if t:
            state -= int(back[t, state])
    if path[0] not in (0, 1):
        raise RuntimeError("Invalid CTC backtrace")
    result = []
    for i, target in enumerate(targets):
        frames = np.nonzero(path == 2*i+1)[0]
        if not len(frames):
            raise RuntimeError("CTC path skipped a target")
        result.append((int(frames[0]), int(frames[-1]+1), float(emissions[frames, target].mean())))
    return result


def sha256_file(path: Path) -> str:
    h=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1<<20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_model(model_dir):
    for filename, (_, expected) in MODEL_FILES.items():
        if sha256_file(model_dir/filename) != expected:
            raise ValueError(f"Model file {filename} does not match the pinned pretrained checkpoint")


def waveform(audio, tempo=1.0):
    cmd=["ffmpeg","-v","error","-i",str(audio)]
    if tempo!=1.0:
        cmd += ["-af",f"atempo={tempo}"]
    cmd += ["-f","f32le","-ac","1","-ar",str(SAMPLE_RATE),"-"]
    return np.frombuffer(subprocess.check_output(cmd),dtype="<f4")


def wav2vec2_geometry(config):
    """Compute input-sample stride and receptive field without hardcoding it."""
    stride, receptive = 1, 1
    for k,s in zip(config["conv_kernel"],config["conv_stride"],strict=True):
        receptive += (k-1)*stride
        stride *= s
    return stride, receptive


def infer(audio: Path, model_dir: Path, *, chunk_seconds=DEFAULT_CHUNK, context_seconds=DEFAULT_CONTEXT, threads=4, tempo=1.0):
    import onnxruntime as ort
    ort.disable_telemetry_events()
    config = json.loads((model_dir/"config.json").read_text())
    preproc = json.loads((model_dir/"preprocessor_config.json").read_text())
    if preproc.get("sampling_rate") != SAMPLE_RATE or config.get("add_adapter",False):
        raise ValueError("Expected 16 kHz non-adapter Wav2Vec2 CTC model")
    stride, receptive = wav2vec2_geometry(config)
    if not chunk_seconds > 0 or context_seconds < 0 or not 0.5 <= tempo <= 2.0:
        raise ValueError("Invalid chunk/context duration")
    x = waveform(audio,tempo)
    original_samples = len(waveform(audio)) if tempo != 1.0 else len(x)
    if not len(x) or not np.isfinite(x).all():
        raise ValueError("Empty or invalid input waveform")
    model = model_dir/"model_int8.onnx"
    options=ort.SessionOptions()
    options.intra_op_num_threads=threads
    options.inter_op_num_threads=1
    session=ort.InferenceSession(str(model),sess_options=options,providers=["CPUExecutionProvider"])
    print("ONNX input/output:", [(i.name,i.shape,i.type) for i in session.get_inputs()],[(o.name,o.shape) for o in session.get_outputs()],flush=True)
    step=max(stride, round(chunk_seconds*SAMPLE_RATE/stride)*stride)
    context=round(context_seconds*SAMPLE_RATE/stride)*stride
    all_logits, all_centers = [], []
    for core in range(0,len(x),step):
        left=max(0, core-context)
        right=min(len(x), core+step+context)
        cur=x[left:right].astype(np.float32,copy=True)
        if preproc.get("do_normalize",True):
            cur=(cur-cur.mean())/np.sqrt(cur.var()+1e-7)
        inputs={"input_values":cur[None,:]}
        if "attention_mask" in [i.name for i in session.get_inputs()]:
            inputs["attention_mask"]=np.ones((1,len(cur)),dtype=np.int64)
        logits=session.run(["logits"],inputs)[0][0]
        if logits.ndim!=2 or logits.shape[1]!=config["vocab_size"]:
            raise ValueError(f"Unexpected CTC logits shape {logits.shape}")
        centers=left+np.arange(len(logits))*stride+(receptive-1)/2
        keep=(centers>=core)&(centers<core+step)
        all_logits.append(logits[keep]); all_centers.append(centers[keep])
        print(f"Inferred {min(core+step,len(x))/SAMPLE_RATE:.1f}/{len(x)/SAMPLE_RATE:.1f}s",flush=True)
    centers=np.concatenate(all_centers)/SAMPLE_RATE
    if len(centers)>1 and not np.allclose(np.diff(centers),stride/SAMPLE_RATE,atol=1e-7):
        raise RuntimeError("Stitched emissions are not on a contiguous time grid")
    scale=original_samples/len(x)
    return log_softmax(np.concatenate(all_logits)), centers*scale, stride*scale/SAMPLE_RATE, original_samples/SAMPLE_RATE


def align_lines(groups, vocab, blank, lp, centers, frame_step, audio_duration):
    targets, ranges, normalized = encode_groups(groups,vocab)
    spans = ctc_viterbi(lp, targets, blank)
    inverse={i:s for s,i in vocab.items()}
    cues, diagnostics=[],[]
    for i,((a,b),group,norm) in enumerate(zip(ranges,groups,normalized,strict=True),1):
        first,last=spans[a][0],spans[b-1][1]
        start=max(0.0,centers[first]-frame_step/2)
        end=min(audio_duration,centers[last-1]+frame_step/2)
        lexical=[x for j,x in enumerate(spans[a:b],a) if targets[j]!=vocab["|"]]
        mean_log=float(np.mean([x[2] for x in lexical]))
        low=float(np.mean([x[2]<np.log(.1) for x in lexical]))
        cue=Cue(round(start,3),round(end,3),[i],group,
                "experimental Punjabi character-CTC Viterbi; validate against singing")
        cues.append(cue)
        diagnostics.append({"source_group":i,"normalized":norm,"start":cue.start,"end":cue.end,
            "geometric_mean_token_probability":round(float(np.exp(mean_log)),4),
            "fraction_tokens_below_0_1":round(low,4),
            "tokens":[{"token":inverse[targets[j]],"start":round(max(0,centers[spans[j][0]]-frame_step/2),3),
                       "end":round(min(audio_duration,centers[spans[j][1]-1]+frame_step/2),3),
                       "mean_probability":round(float(np.exp(spans[j][2])),4)} for j in range(a,b)]})
    return cues,diagnostics


def align_recording(audio, groups, model_dir, *, emissions=None, chunk=DEFAULT_CHUNK,
                    context=DEFAULT_CONTEXT, threads=4, analysis_tempo=1.0):
    """Return candidate timing and diagnostics for a Gurmukhi source track."""
    from dataclasses import asdict
    if not groups or any("gurmukhi" not in g for g in groups):
        raise ValueError("Punjabi CTC requires a Gurmukhi track named gurmukhi")
    verify_model(model_dir)
    vocab=json.loads((model_dir/"vocab.json").read_text())
    config=json.loads((model_dir/"config.json").read_text())
    model_hash=sha256_file(model_dir/"model_int8.onnx")
    audio_hash=sha256_file(audio)
    if emissions and emissions.exists():
        with np.load(emissions,allow_pickle=False) as data:
            if str(data["model_sha256"])!=model_hash or str(data["audio_sha256"])!=audio_hash or float(data["chunk"])!=chunk or float(data["context"])!=context or float(data["tempo"])!=analysis_tempo:
                raise ValueError("Cached emissions do not match audio, model or chunk parameters")
            lp,centers,step,total=data["log_probs"],data["centers"],float(data["frame_step"]),float(data["duration"])
    else:
        lp,centers,step,total=infer(audio,model_dir,chunk_seconds=chunk,context_seconds=context,threads=threads,tempo=analysis_tempo)
        if emissions:
            emissions.parent.mkdir(parents=True,exist_ok=True)
            np.savez_compressed(emissions,log_probs=lp,centers=centers,frame_step=step,duration=total,model_sha256=model_hash,audio_sha256=audio_hash,chunk=chunk,context=context,tempo=analysis_tempo)
    cues, diag=align_lines(groups,vocab,config["pad_token_id"],lp,centers,step,total)
    result={"audio":audio.name,"audio_sha256":audio_hash,"duration_seconds":duration(audio),
            "alignment":"Experimental Punjabi character-CTC Viterbi using full supplied transcript; no pause timing used. Token scores are uncalibrated; review sung audio before accepting.",
            "acoustic_model":{"implementation":"Wav2Vec2 ONNX int8","reference_model":MODEL_ID,"reference_revision":MODEL_REVISION,"sha256":model_hash,"frame_step_seconds":step,"chunk_seconds":chunk,"context_seconds":context,"analysis_tempo":analysis_tempo},
            "cues":[asdict(c) for c in cues],"ctc_diagnostics":diag}
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("audio",type=Path);p.add_argument("lyrics",type=Path)
    p.add_argument("--model-dir",required=True,type=Path)
    p.add_argument("--output",required=True,type=Path)
    p.add_argument("--emissions",type=Path,help="Save/reuse .npz emissions tied to audio and model SHA256")
    p.add_argument("--chunk",type=float,default=DEFAULT_CHUNK)
    p.add_argument("--context",type=float,default=DEFAULT_CONTEXT)
    p.add_argument("--threads",type=int,default=4)
    p.add_argument("--analysis-tempo",type=float,default=1.0,help="Speed of analysis copy only; timings mapped approximately to original seconds (0.5–2.0)")
    a=p.parse_args()
    result=align_recording(a.audio,read_groups(a.lyrics),a.model_dir,
                           emissions=a.emissions,chunk=a.chunk,context=a.context,
                           threads=a.threads,analysis_tempo=a.analysis_tempo)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    for d in result["ctc_diagnostics"]:
        print(f"{d['source_group']:2d} {d['start']:7.3f}--{d['end']:7.3f} p={d['geometric_mean_token_probability']:.3f} low={d['fraction_tokens_below_0_1']:.2%}",flush=True)

if __name__=="__main__":
    main()
