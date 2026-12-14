# Hugging Face Space entry: run the starter from the open-source repo (space/space_app.py), fetched fresh on every boot.
# ZeroGPU needs a @spaces.GPU function at startup, so it is declared here before the download (LabelProof uses no GPU).
import io, pathlib, runpy, urllib.request, zipfile
import spaces
def gpu_not_needed(): return "LabelProof runs on CPU; no GPU is used."
gpu_not_needed = spaces.GPU(gpu_not_needed)
z = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen("https://github.com/Bigmanmarsh/labelproof/archive/refs/heads/main.zip", timeout=300).read()))
src = [n for n in z.namelist() if n.endswith("/space/space_app.py")][0]
p = pathlib.Path("/tmp/space_app.py")
p.write_bytes(z.read(src))
runpy.run_path(str(p), run_name="__main__")
