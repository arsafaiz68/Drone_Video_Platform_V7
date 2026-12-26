import React from "react";
import { createRoot } from "react-dom/client";
import { initTheme } from "../shared/theme.js";
import { initAssistant } from "../shared/assistant.js";
import App from "./App.jsx";
import "./styles/compiler.css";

initTheme({ floating: false, defaultTheme: "dark" });
initAssistant({ bottom: 20 }); // Compiler tanpa tombol tema mengambang
createRoot(document.getElementById("root")).render(<React.StrictMode><App /></React.StrictMode>);
