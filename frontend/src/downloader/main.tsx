import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./style.css";
import { initTheme } from "../shared/theme.js";
import { initAssistant } from "../shared/assistant.js";

initTheme();
initAssistant();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
