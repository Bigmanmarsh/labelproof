# Hugging Face Space entry: run the starter from the open-source repo (space/space_app.py), fetched fresh on every boot.
import io, pathlib, runpy, urllib.request, zipfile
z = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen("https://github.com/Bigmanmarsh/labelproof/archive/refs/heads/main.zip", timeout=300).read()))
src = [n for n in z.namelist() if n.endswith("/space/space_app.py")][0]
p = pathlib.Path("/tmp/space_app.py")
p.write_bytes(z.read(src))
runpy.run_path(str(p), run_name="__main__")
