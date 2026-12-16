import { useRef, useState } from "react";
import { api } from "../services/api.js";
import { useAction } from "./ui.jsx";

/** Tombol unggah file model hasil training: .json (config AI pengenalan titik) atau .onnx (detektor objek). */
export default function ModelUploadButton({ onDone, label = "Unggah file model…", className = "btn btn-primary", accept = ".json,.onnx" }) {
  const ref = useRef(null);
  const [pct, setPct] = useState(null);
  const [run] = useAction();
  const pick = (e) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (!f) return;
    setPct(0);
    run(() => api.uploadModelFile(f, true, setPct).finally(() => setPct(null)),
      `“${f.name}” dimuat dan diaktifkan`).then((r) => r && onDone && onDone(r));
  };
  return (
    <>
      <input ref={ref} type="file" accept={accept} style={{ display: "none" }} onChange={pick} />
      <button className={className} disabled={pct != null} onClick={() => ref.current?.click()}>
        {pct != null ? `Mengunggah… ${Math.round(pct * 100)}%` : label}
      </button>
    </>
  );
}
