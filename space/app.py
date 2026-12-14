# Hugging Face Space entry: fetch the real starter from the open-source repo and run it (see space/space_app.py).
import pathlib, runpy, urllib.request
try:  # free Spaces run on ZeroGPU, which expects one GPU function; LabelProof needs no GPU, so this is a no-op
    import spaces
    @spaces.GPU
    def _no_gpu_needed():
        return None
except Exception:
    pass
p = pathlib.Path("/tmp/space_app.py")
p.write_bytes(urllib.request.urlopen("https://raw.githubusercontent.com/Bigmanmarsh/labelproof/main/space/space_app.py", timeout=120).read())
runpy.run_path(str(p), run_name="__main__")
