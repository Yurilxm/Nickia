// Aba "Gerar áudio".
import * as api from "./api.js";
import { $, showMsg, hideMsg, setProgress, escapeHtml, STAGE_LABEL } from "./ui.js";
import { modalAlert } from "./modal.js";

let currentJobId = null;
let lastBody = null;  // para reuso em "gerar outra versao"

export function init() {
  $("#btnAudio").addEventListener("click", () => onGenerate());
  $("#btnCancelAudio").addEventListener("click", onCancel);

  // Múltiplas vozes: botão para adicionar segmento
  $("#addSegmentBtn").addEventListener("click", addSegmentRow);
  $("#segmentsContainer").addEventListener("click", (e) => {
    const btn = e.target.closest(".remove-segment");
    if (btn) removeSegmentRow(btn);
  });

  // Delegação: botão "Gerar outra versão" no resultado
  $("#resultAudio").addEventListener("click", (e) => {
    const t = e.target.closest("button[data-action='regen']");
    if (!t) return;
    const seed = Math.floor(Math.random() * 1000000);
    onGenerate({ ...(lastBody || {}), seed });
  });
}

function addSegmentRow() {
  const container = $("#segmentsContainer");
  const voices = Array.from($("#voice").options).map(o => o.value).filter(v => v);
  const voicesHtml = voices.map(v => `<option value="${escapeHtml(v)}">${escapeHtml(v.replace(/\.wav$/, ""))}</option>`).join("");

  const div = document.createElement("div");
  div.className = "segment-row";
  div.innerHTML = `
    <textarea class="segment-text" placeholder="Texto para este segmento..." rows="2"></textarea>
    <select class="segment-voice">
      <option value="">(voz padrão)</option>
      ${voicesHtml}
    </select>
    <button type="button" class="iconbtn danger remove-segment" title="Remover segmento"><i class="ri-delete-bin-line"></i></button>
  `;
  container.appendChild(div);
}

function removeSegmentRow(btn) {
  const row = btn.closest(".segment-row");
  if (row) row.remove();
}

function collectSegments() {
  const rows = $("#segmentsContainer").querySelectorAll(".segment-row");
  const segments = [];
  for (const row of rows) {
    const text = row.querySelector(".segment-text").value.trim();
    const voice = row.querySelector(".segment-voice").value || null;
    if (text) segments.push({ text, voice });
  }
  return segments.length ? segments : null;
}

async function onGenerate(override = null) {
  const text = override?.text ?? $("#text").value.trim();
  if (!text && !override?.segments) {
    modalAlert("Falta o texto", "Escreva o que você quer que a Nickia fale antes de gerar.");
    return;
  }

  hideMsg($("#smsgAudio"));
  $("#resultAudio").className = "result";
  $("#resultAudio").innerHTML = "";
  $("#pboxAudio").classList.add("on");
  setProgress("Audio", 0, "Enviando...", "");
  $("#btnAudio").disabled = true;
  $("#btnCancelAudio").style.display = "block";

  // Se há segments, usa API nova; senão usa API legada
  const segments = override?.segments ?? collectSegments();
  const body = {
    text,
    name: override?.name ?? ($("#audioName").value.trim() || null),
    voice: override?.voice ?? ($("#voice").value || null),
    segments: segments,
    exaggeration: override?.exaggeration ?? parseFloat($("#exaggeration").value),
    cfg_weight: override?.cfg_weight ?? parseFloat($("#cfg_weight").value),
    temperature: override?.temperature ?? parseFloat($("#temperature").value),
    seed: override?.seed ?? null,
  };
  lastBody = body;

  try {
    const d = await api.startGenerate(body);
    currentJobId = d.job_id;
    await api.pollJob(d.job_id, onTick);
  } catch (e) {
    showMsg($("#smsgAudio"), "Erro: " + e.message, "err");
    $("#pboxAudio").classList.remove("on");
  } finally {
    $("#btnAudio").disabled = false;
    $("#btnCancelAudio").style.display = "none";
    currentJobId = null;
  }
}

function onTick(j) {
  setProgress("Audio", j.progress || 0, STAGE_LABEL[j.status] || j.status, j.current_sentence);

  if (j.status === "done") {
    setProgress("Audio", 100, "Pronto!", "");
    renderResult(j.result);
    window.dispatchEvent(new CustomEvent("nickia:history-updated"));
    return true;
  }
  if (j.status === "error") {
    showMsg($("#smsgAudio"), "Falhou: " + (j.error || "erro"), "err");
    return true;
  }
  if (j.status === "cancelled") {
    showMsg($("#smsgAudio"), "Geração cancelada.", "warn");
    $("#pboxAudio").classList.remove("on");
    return true;
  }
  return false;
}

function renderResult(res) {
  const el = $("#resultAudio");
  el.className = "result on";
  el.innerHTML = `
    <div class="meta">
      <span><i class="ri-time-line"></i> <b>${res.duration_s}s</b> de áudio</span>
      <span><i class="ri-flashlight-line"></i> gerado em <b>${res.elapsed_s || 0}s</b></span>
      <span><i class="ri-file-list-3-line"></i> <b>${res.sentences.length}</b> frase(s)</span>
    </div>
    <audio controls autoplay src="${res.mp3_url}?t=${Date.now()}"></audio>
    <div class="actions">
      <a class="download-btn" href="${res.mp3_url}" download><i class="ri-download-2-line"></i> Baixar MP3</a>
      <a class="download-btn" href="${res.wav_url}" download><i class="ri-download-2-line"></i> Baixar WAV</a>
      <button class="ghost" data-action="regen" style="margin-left:auto">
        <i class="ri-refresh-line"></i> Gerar outra versão
      </button>
    </div>
    <details style="margin-top:14px">
      <summary>Ver frases geradas</summary>
      <ol style="font-size:13px;color:var(--muted);line-height:1.7;margin:8px 0 0 18px">
        ${res.sentences.map(s => `<li>${escapeHtml(s)}</li>`).join("")}
      </ol>
    </details>
  `;
}

async function onCancel() {
  if (!currentJobId) return;
  try {
    await api.cancelJob(currentJobId);
  } catch (e) {
    console.error(e);
  }
}