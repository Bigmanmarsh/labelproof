// Where the engine (HydraDB + SelfGraph) runs: two free Hugging Face Spaces, main then backup.
// The page tries them in order, then falls back to answers recorded from the same engine (saved.json).
window.LP_API = ["https://bigmanmarsh-labelproof.hf.space/lp", "https://bigmanmarsh-labelproof-backup.hf.space/lp"];
