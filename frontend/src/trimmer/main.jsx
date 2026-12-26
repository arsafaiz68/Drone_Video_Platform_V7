import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import "./styles/app.css";
import { initTheme } from "../shared/theme.js";
import { initAssistant } from "../shared/assistant.js";

initTheme();
initAssistant();

createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
