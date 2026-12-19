import { setNonce } from "get-nonce";
import { createRoot } from "react-dom/client";

import { App } from "./App";
import "./app.css";

// Cream paper by day, carbon by night, following the device.
const dark = window.matchMedia("(prefers-color-scheme: dark)");
const paper = () => (document.documentElement.dataset.paper = dark.matches ? "carbon" : "cream");
dark.addEventListener("change", paper);
paper();
document.body.classList.add("paper");

// The dialog adds a <style> element to lock scrolling; the page's policy allows only this one.
const nonce = document.querySelector<HTMLMetaElement>('meta[name="csp-nonce"]')?.content;
if (nonce) setNonce(nonce);
history.scrollRestoration = "manual";

createRoot(document.getElementById("app")!).render(<App />);
