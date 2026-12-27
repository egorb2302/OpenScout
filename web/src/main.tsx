import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/inter";
import "@fontsource-variable/jetbrains-mono";
import "./styles/index.css";
import App from "./App";

const container = document.getElementById("root");
if (!container) throw new Error("Root element is missing");
createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

const wait = (ms: number) => new Promise<void>((resolve) => window.setTimeout(resolve, ms));

async function handOff() {
  const minimum = wait(380);
  const fonts = Promise.race([document.fonts.ready.catch(() => undefined), wait(1200)]);
  await Promise.all([minimum, fonts]);
  await new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
  const documentElement = document.documentElement;
  documentElement.classList.remove("is-loading");
  documentElement.classList.add("is-ready");
  const cover = document.getElementById("boot-cover");
  if (cover) {
    cover.classList.add("is-leaving");
    window.setTimeout(() => cover.remove(), 260);
  }
}

void handOff();
