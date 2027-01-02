"""Local UVR MDX instrumental separation for user-supplied recordings only."""
from __future__ import annotations
import numpy as np
from scipy import fft

from .audio import validate_audio, SAMPLE_RATE
from .timeline import sha256_file

MODEL_NAME = "UVR-MDX-NET-Inst_3.onnx"
MODEL_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/source-separation-models/" + MODEL_NAME
MODEL_SHA256 = "ac776034718c9df1c3cc6ab41408642d65671e903851a4876273dfef46307b69"
N_FFT, HOP, FREQ, FRAMES = 6144, 1024, 3072, 256


def separate_pcm(x, infer, *, n_fft=N_FFT, hop=HOP, freq=FREQ, frames=FRAMES,
                 overlap=.25, progress=None):
    """Spectral inference with explicit stereo/real-imag order and overlap-add.

    infer accepts and returns [1, 4, frequency, frames] float32. Chunk size and
    FFT parameters default to the pinned Inst_3 model. No pitch or time changes.
    """
    x = validate_audio(x)
    if not (0 < hop <= n_fft//2 and 0 < freq <= n_fft//2+1 and frames>1
            and n_fft%2==0 and 0 < overlap < .8):
        raise ValueError("Invalid MDX spectral settings")
    size = hop*(frames-1)
    step = max(1, int(size*(1-overlap)))
    window = np.hanning(n_fft+1)[:-1].astype(np.float32)
    total = len(x)
    output = np.zeros((total,2),np.float32)
    weights = np.zeros(total,np.float32)
    starts = list(range(0,total,step))
    cross = size-step
    for count,start in enumerate(starts,1):
        n = min(size,total-start)
        block = np.zeros((size,2),np.float32)
        block[:n] = x[start:start+n]
        padded = np.pad(block.T, ((0,0),(n_fft//2,n_fft//2)))
        windows = np.lib.stride_tricks.sliding_window_view(padded,n_fft,axis=-1)[:,::hop,:]
        spec = fft.rfft(windows*window,axis=-1).transpose(0,2,1)
        spec = spec[:,:freq,:]
        inp = np.stack((spec.real,spec.imag),axis=1).reshape(1,4,freq,frames)
        pred = np.asarray(infer(np.ascontiguousarray(inp,dtype=np.float32)),dtype=np.float32)
        if pred.shape != inp.shape or not np.isfinite(pred).all():
            raise ValueError("Unexpected separation model output")
        z = pred.reshape(2,2,freq,frames)
        complex_spec = z[:,0]+1j*z[:,1]
        complex_spec = np.pad(complex_spec,((0,0),(0,n_fft//2+1-freq),(0,0)))
        time_frames = fft.irfft(complex_spec.transpose(0,2,1),n=n_fft,axis=-1)
        wave = np.zeros((2,size+n_fft),np.float32)
        window_sum = np.zeros(size+n_fft,np.float32)
        for i in range(frames):
            a = i*hop
            wave[:,a:a+n_fft] += time_frames[:,i]*window
            window_sum[a:a+n_fft] += window**2
        wave /= np.maximum(window_sum,1e-8)[None,:]
        decoded = wave[:,n_fft//2:n_fft//2+n].T
        weight = np.ones(n,np.float32)
        if start and cross:
            k=min(cross,n)
            weight[:k] *= np.sin((np.arange(k)+.5)/cross*np.pi/2)**2
        if start+size<total and cross:
            k=min(cross,n)
            weight[-k:] *= np.cos((np.arange(k)+.5)/cross*np.pi/2)**2
        output[start:start+n] += decoded*weight[:,None]
        weights[start:start+n] += weight
        if progress:
            progress(count,len(starts))
    if np.any(weights<=0):
        raise RuntimeError("Separation overlap left uncovered samples")
    instrumental = output/weights[:,None]
    return instrumental, x-instrumental


def separate_model(x, model, *, progress=None, threads=2):
    """Verify the known model and run on CPU. No audio leaves the process."""
    if sha256_file(model) != MODEL_SHA256:
        raise ValueError("Unrecognized model hash: expected pinned Inst_3 ONNX")
    if type(threads) is not int or not 1 <= threads <= 16:
        raise ValueError("Expected threads in 1..16")
    import onnxruntime as ort
    ort.disable_telemetry_events()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads
    opts.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model),sess_options=opts,providers=["CPUExecutionProvider"])
    inp = session.get_inputs()[0].name
    return separate_pcm(x, lambda batch:session.run(None,{inp:batch})[0],progress=progress)
