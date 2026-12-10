// Ponto de entrada: navegacao entre abas + init dos modulos.
import * as audio from "./audio.js";
import * as video from "./video.js";
import * as history from "./history.js";
import * as pronunciation from "./pronunciation.js";
import { registerShortcuts } from "./ui.js";

function initTabs() {
  const tabs = document.querySelectorAll(".tab");
  const panels = document.querySelectorAll(".tab-panel");
  tabs.forEach(t => {
    t.addEventListener("click", () => {
      const target = t.dataset.tab;
      tabs.forEach(x => x.classList.toggle("active", x === t));
      panels.forEach(p => p.classList.toggle("active", p.id === "panel-" + target));
    });
  });
}

function safe(name, fn) {
  try { fn(); console.log("[main] " + name + " OK"); }
  catch (e) { console.error("[main] " + name + " FALHOU:", e); }
}

document.addEventListener("DOMContentLoaded", () => {
  safe("tabs", initTabs);
  safe("audio", audio.init);
  safe("video", video.init);
  safe("history", history.init);
  safe("pronunciation", pronunciation.init);
  safe("loadVoices", history.loadVoices);

  // Registra atalhos globais
  registerShortcuts({
    "Space": () => {
      // Play/pause no primeiro áudio do histórico se não estiver em input
      const audioEl = document.querySelector("#history audio, #resultAudio audio");
      if (audioEl && !document.activeElement.closest("input, textarea")) {
        if (audioEl.paused) audioEl.play(); else audioEl.pause();
      }
    },
    "Delete": () => {
      // Apaga item selecionado do histórico (foco no botão delete)
      const focused = document.querySelector(".history-item:focus-within, .history-item:hover");
      if (focused) {
        const btn = focused.querySelector(".danger");
        if (btn) btn.click();
      }
    },
    "Ctrl+Enter": () => {
      // Gera narração se estiver na aba de áudio e tiver texto
      const textEl = document.getElementById("text");
      if (textEl && textEl.value.trim() && document.getElementById("panel-audio").classList.contains("active")) {
        document.getElementById("btnAudio").click();
      }
    },
  });
});
