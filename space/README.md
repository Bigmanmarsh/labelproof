# Hosting the engine on a free Hugging Face Space

The Space (Gradio SDK, free CPU Basic: 2 vCPU, 16 GB) holds only `app.py` and `requirements.txt` from this folder.
`app.py` downloads `space_app.py` from this repo and runs it: it pulls the official HydraDB 0.5.0 image from
ghcr.io, runs `graph-node` with the image's own libraries, builds the label graph inside it, then serves the app.
Until the graph is built (about 20 minutes after each Space restart) every `/api/` call answers 503 with the boot
stage, and the website falls back to answers recorded from the same engine, with a visible notice.

Space secret: `NANOGPT_API_KEY` (or `OPENROUTER_API_KEY`), for written answers. Without it the engine still
retrieves, cites and refuses, but writes no prose.
