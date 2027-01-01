// Voice input, text-to-speech, translation, language dropdown & loading states for KaamSetu.
// - Input: records audio with MediaRecorder and sends it to POST /api/speech (Sarvam AI / Bhashini).
//   Uses browser SpeechRecognition directly when no speech provider is configured.
//   Falls back to it if MediaRecorder is unavailable or /api/speech returns 501.
// - Replies (TTS): tries browser speechSynthesis first, then falls back to POST /api/tts (Sarvam AI / Bhashini).
(function () {
  const labels = window.SPEECH_LABELS || {
    speak: 'Speak',
    listen: 'Listen',
    stop: 'Stop',
    listening: 'Listening... tap to stop',
    transcribing: 'Transcribing...',
    voice_unsupported: 'Voice not supported - type instead',
    voice_error: 'Could not hear clearly. Tap Speak again or type below.',
    voice_mic_denied: 'Microphone is blocked. Allow mic access or type below.',
    voice_server_missing: 'Voice server is not set up. Please type below.',
    working_ai: 'Working on it...',
    something_wrong: 'Something went wrong. Please try again.',
    translate: 'Translate',
    translating: 'Translating...',
  };
  const speechLang = window.SPEECH_LANG || 'en-IN';
  const appLang = window.APP_LANG || 'en';
  const BrowserRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  const canRecord = !!(window.MediaRecorder && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);

  const MIC_SVG =
    '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M12 2a3 3 0 0 1 3 3v6a3 3 0 0 1-6 0V5a3 3 0 0 1 3-3z"/>' +
    '<path d="M19 10v1a7 7 0 0 1-14 0v-1M12 18v4M8 22h8"/></svg>';

  const PLAY_SVG =
    '<svg class="ico-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/>' +
    '<path d="M15.5 8.5a5 5 0 0 1 0 7"/></svg>';

  // ---------------------------------------------------------------- Language dropdown
  const langSelect = document.getElementById('lang-select');
  if (langSelect) {
    langSelect.addEventListener('change', () => {
      if (langSelect.value) window.location = langSelect.value;
    });
  }

  // ---------------------------------------------------------------- Form submit loading spinners
  document.querySelectorAll('form[data-loading]').forEach((form) => {
    form.addEventListener('submit', () => {
      const btn = form.querySelector('button[type="submit"]:not([name="action"]), button[type="submit"]:focus') ||
                  form.querySelector('button[type="submit"]');
      if (!btn || btn.classList.contains('is-loading')) return;
      btn.classList.add('is-loading');
      btn.setAttribute('aria-busy', 'true');
      const spin = document.createElement('span');
      spin.className = 'spinner';
      spin.setAttribute('aria-hidden', 'true');
      btn.prepend(spin);
      const textNode = btn.querySelector('.btn-label');
      if (textNode) textNode.textContent = labels.working_ai;
    });
  });

  // ---------------------------------------------------------------- TTS
  let currentAudio = null;
  let currentBtn = null;

  function setBtnState(btn, playing) {
    if (!btn) return;
    btn.classList.toggle('on', playing);
    btn.innerHTML = PLAY_SVG + '<span></span>';
    btn.querySelector('span').textContent = playing ? labels.stop : labels.listen;
  }

  function stopSpeech() {
    if (window.speechSynthesis) {
      try { window.speechSynthesis.cancel(); } catch (_) {}
    }
    if (currentAudio) {
      try { currentAudio.pause(); } catch (_) {}
      currentAudio = null;
    }
    if (currentBtn) {
      setBtnState(currentBtn, false);
      currentBtn = null;
    }
  }

  function findBrowserVoice(langCode) {
    if (!window.speechSynthesis || !window.speechSynthesis.getVoices) return null;
    const voices = window.speechSynthesis.getVoices() || [];
    const target = (langCode || 'en-IN').toLowerCase();
    const prefix = target.split('-')[0];
    return (
      voices.find((v) => (v.lang || '').toLowerCase() === target) ||
      voices.find((v) => (v.lang || '').toLowerCase().startsWith(prefix)) ||
      null
    );
  }

  async function speakViaServer(text, btn) {
    const res = await fetch('/api/tts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, lang: appLang }),
    });
    if (!res.ok) {
      setBtnState(btn, false);
      if (currentBtn === btn) currentBtn = null;
      return false;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    currentAudio = audio;
    const cleanup = () => {
      URL.revokeObjectURL(url);
      if (currentAudio === audio) currentAudio = null;
      if (currentBtn === btn) {
        setBtnState(btn, false);
        currentBtn = null;
      }
    };
    audio.onended = cleanup;
    audio.onerror = cleanup;
    await audio.play();
    return true;
  }

  function speakText(text, btn) {
    const clean = (text || '').trim();
    if (!clean) return;
    const wasSame = btn && currentBtn === btn;
    stopSpeech();
    if (wasSame) return;

    currentBtn = btn || null;
    setBtnState(btn, true);

    const hasBrowserTTS = !!(window.speechSynthesis && window.SpeechSynthesisUtterance);
    const voice = hasBrowserTTS ? findBrowserVoice(speechLang) : null;

    if (hasBrowserTTS && (voice || !window.SERVER_SPEECH)) {
      try {
        const utt = new SpeechSynthesisUtterance(clean);
        utt.lang = speechLang;
        if (voice) utt.voice = voice;
        let fellBack = false;
        utt.onend = () => {
          if (!fellBack && currentBtn === btn) {
            setBtnState(btn, false);
            currentBtn = null;
          }
        };
        utt.onerror = () => {
          if (window.SERVER_SPEECH && !fellBack) {
            fellBack = true;
            speakViaServer(clean, btn).catch(() => {
              setBtnState(btn, false);
              if (currentBtn === btn) currentBtn = null;
            });
          } else if (currentBtn === btn) {
            setBtnState(btn, false);
            currentBtn = null;
          }
        };
        window.speechSynthesis.speak(utt);
        return;
      } catch (_) {}
    }

    speakViaServer(clean, btn).catch(() => {
      setBtnState(btn, false);
      if (currentBtn === btn) currentBtn = null;
    });
  }

  function attachTTS(msgEl, rawText) {
    if (!msgEl || msgEl.querySelector('.tts-btn')) return;
    const text = (rawText !== undefined ? rawText : msgEl.textContent || '').trim();
    if (!text) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'tts-btn';
    setBtnState(btn, false);
    btn.setAttribute('aria-label', labels.listen);
    btn.addEventListener('click', () => speakText(text, btn));
    msgEl.appendChild(document.createElement('br'));
    msgEl.appendChild(btn);
  }

  window.kaamsetuSpeak = speakText;
  window.kaamsetuStopSpeech = stopSpeech;
  window.kaamsetuAttachTTS = attachTTS;

  document.querySelectorAll('.msg.assistant').forEach((el) => attachTTS(el));

  // ---------------------------------------------------------------- STT
  function appendTranscript(field, text) {
    const clean = (text || '').trim();
    if (!clean) return;
    field.value = (field.value ? field.value + ' ' : '') + clean;
    field.dispatchEvent(new Event('input', { bubbles: true }));
  }

  function setMicLabel(btn, text) {
    btn.innerHTML = MIC_SVG + '<span></span>';
    btn.querySelector('span').textContent = text;
  }

  function showHint(el, msg, isError) {
    if (!el) return;
    el.textContent = msg || '';
    el.classList.toggle('is-error', !!isError);
    el.hidden = !msg;
  }

  function startBrowserFallback(btn, field, hintEl, onDone) {
    if (!BrowserRec) {
      btn.classList.add('is-error');
      showHint(hintEl, labels.voice_server_missing, true);
      onDone();
      return;
    }
    const rec = new BrowserRec();
    rec.lang = speechLang;
    rec.interimResults = false;
    rec.onresult = (e) => {
      const text = Array.from(e.results).map((r) => r[0].transcript).join(' ');
      appendTranscript(field, text);
    };
    rec.onerror = () => {
      btn.classList.add('is-error');
      showHint(hintEl, labels.voice_error, true);
    };
    rec.onend = () => {
      btn.classList.remove('on');
      setMicLabel(btn, labels.speak);
      onDone();
    };
    btn.classList.remove('is-error');
    btn.classList.add('on');
    setMicLabel(btn, labels.listening);
    rec.start();
    return rec;
  }

  function pickAudioMime() {
    if (!window.MediaRecorder || !MediaRecorder.isTypeSupported) return '';
    for (const mime of ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4']) {
      if (MediaRecorder.isTypeSupported(mime)) return mime;
    }
    return '';
  }

  function extForMime(mime) {
    if ((mime || '').includes('ogg')) return '.ogg';
    if ((mime || '').includes('mp4')) return '.m4a';
    if ((mime || '').includes('wav')) return '.wav';
    return '.webm';
  }

  function initVoiceField(field) {
    if (!field || field.dataset.voiceReady === '1') return;
    field.dataset.voiceReady = '1';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'mic';
    const supported = canRecord || !!BrowserRec;
    setMicLabel(btn, supported ? labels.speak : labels.voice_unsupported);
    btn.disabled = !supported;
    field.insertAdjacentElement('beforebegin', btn);

    const hintEl = document.createElement('span');
    hintEl.className = 'speech-hint';
    hintEl.hidden = !supported ? false : true;
    if (!supported) hintEl.textContent = labels.voice_unsupported;
    btn.insertAdjacentElement('afterend', hintEl);

    if (!supported) return;

    let recorder = null;
    let stream = null;
    let chunks = [];
    let browserRec = null;

    function resetBtn() {
      btn.classList.remove('on');
      setMicLabel(btn, labels.speak);
      btn.disabled = false;
    }

    async function uploadAudio(blob, mime) {
      btn.disabled = true;
      btn.classList.remove('is-error');
      btn.innerHTML = '<span class="spinner" aria-hidden="true"></span><span></span>';
      btn.querySelector('span:last-child').textContent = labels.transcribing;
      showHint(hintEl, '', false);
      const fd = new FormData();
      fd.append('audio', blob, 'recording' + extForMime(mime));
      fd.append('lang', appLang);
      try {
        const res = await fetch('/api/speech', { method: 'POST', body: fd });
        const data = await res.json().catch(() => ({}));
        if (res.status === 501) {
          resetBtn();
          if (BrowserRec) {
            browserRec = startBrowserFallback(btn, field, hintEl, () => { browserRec = null; });
          } else {
            btn.classList.add('is-error');
            showHint(hintEl, labels.voice_server_missing, true);
          }
          return;
        }
        if (!res.ok) {
          btn.classList.add('is-error');
          showHint(hintEl, data.error || labels.voice_error, true);
          resetBtn();
          return;
        }
        appendTranscript(field, data.text || '');
        resetBtn();
      } catch (_) {
        btn.classList.add('is-error');
        showHint(hintEl, labels.something_wrong, true);
        resetBtn();
      }
    }

    btn.addEventListener('click', async () => {
      if (browserRec) {
        browserRec.stop();
        return;
      }
      if (recorder && recorder.state === 'recording') {
        recorder.stop();
        return;
      }
      btn.classList.remove('is-error');
      showHint(hintEl, '', false);

      if (!window.SERVER_SPEECH && BrowserRec) {
        browserRec = startBrowserFallback(btn, field, hintEl, () => { browserRec = null; });
        return;
      }

      if (canRecord) {
        try {
          stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        } catch (_) {
          if (BrowserRec) {
            browserRec = startBrowserFallback(btn, field, hintEl, () => { browserRec = null; });
          } else {
            btn.classList.add('is-error');
            showHint(hintEl, labels.voice_mic_denied, true);
          }
          return;
        }
        const mime = pickAudioMime();
        chunks = [];
        recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
        recorder.ondataavailable = (ev) => { if (ev.data && ev.data.size > 0) chunks.push(ev.data); };
        recorder.onstop = () => {
          const usedMime = (recorder && recorder.mimeType) || mime || 'audio/webm';
          if (stream) {
            stream.getTracks().forEach((tr) => tr.stop());
            stream = null;
          }
          recorder = null;
          btn.classList.remove('on');
          const blob = new Blob(chunks, { type: usedMime });
          if (blob.size === 0) { resetBtn(); return; }
          uploadAudio(blob, usedMime);
        };
        btn.classList.add('on');
        setMicLabel(btn, labels.listening);
        recorder.start();
        return;
      }

      browserRec = startBrowserFallback(btn, field, hintEl, () => { browserRec = null; });
    });
  }

  window.kaamsetuInitVoice = initVoiceField;
  document.querySelectorAll('[data-voice]').forEach(initVoiceField);

  // ---------------------------------------------------------------- Job summary Listen button
  function initSummaryListen(scope) {
    if (!('speechSynthesis' in window) || !('SpeechSynthesisUtterance' in window)) return;
    const container = scope || document;
    const root = container.querySelector('.job-detail-root');
    if (!root) return;
    const btn = root.querySelector('#summary-listen-btn');
    const textEl = root.querySelector('#top-summary-text');
    if (!btn || !textEl || btn.dataset.listenReady === '1') return;
    btn.dataset.listenReady = '1';
    btn.hidden = false;

    const labelSpan = btn.querySelector('span');
    const listenLabel = root.dataset.listenLabel || labels.listen;
    const stopLabel = root.dataset.stopLabel || labels.stop;
    const whatToDoLabel = root.dataset.whatToDo || 'What to do';
    const stepLabel = root.dataset.stepWord || 'Step';
    const langCode = root.dataset.speechLang || speechLang;
    let speaking = false;

    function buildSpeechText() {
      const parts = [];
      const jobTitleEl = root.querySelector('.summary-hero h2');
      if (jobTitleEl && jobTitleEl.textContent.trim()) {
        parts.push(jobTitleEl.textContent.trim() + '.');
      }
      root.querySelectorAll('.summary-hero .meta-item').forEach((el) => {
        const txt = (el.textContent || '').trim();
        if (txt) parts.push(txt + '.');
      });
      const summary = (textEl.textContent || '').trim();
      if (summary) parts.push(summary);
      const stepNodes = root.querySelectorAll('.stepper > li');
      if (stepNodes.length > 0) {
        parts.push(whatToDoLabel + '.');
        stepNodes.forEach((li, idx) => {
          const titleEl = li.querySelector('.step-title');
          const lineEl = li.querySelector('.step-oneline');
          const title = titleEl ? titleEl.textContent.trim() : '';
          const line = lineEl ? lineEl.textContent.trim() : '';
          if (title || line) {
            parts.push(stepLabel + ' ' + (idx + 1) + ': ' + title + (title && line ? '. ' : '') + line);
          }
        });
      }
      return parts.filter(Boolean).join(' ');
    }

    function reset() {
      speaking = false;
      btn.classList.remove('on');
      if (labelSpan) labelSpan.textContent = listenLabel;
    }

    btn.addEventListener('click', () => {
      if (speaking) {
        window.speechSynthesis.cancel();
        reset();
        return;
      }
      window.speechSynthesis.cancel();
      const utt = new SpeechSynthesisUtterance(buildSpeechText());
      utt.lang = langCode;
      const match = findBrowserVoice(langCode);
      if (match) utt.voice = match;
      utt.onend = reset;
      utt.onerror = reset;
      speaking = true;
      btn.classList.add('on');
      if (labelSpan) labelSpan.textContent = stopLabel;
      window.speechSynthesis.speak(utt);
    });
  }

  window.kaamsetuInitSummaryListen = initSummaryListen;
  initSummaryListen(document);

  // ---------------------------------------------------------------- Translation
  document.addEventListener('click', async (ev) => {
    const btn = ev.target.closest('.translate-btn');
    if (!btn) return;
    const box = btn.parentElement.querySelector('.translated-out');
    if (!box) return;
    btn.disabled = true;
    btn.textContent = labels.translating;
    try {
      const res = await fetch('/api/translate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          text: btn.dataset.text || '',
          source_lang: btn.dataset.source || 'auto',
          target_lang: appLang,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.text) {
        box.textContent = data.text;
        box.hidden = false;
      } else {
        box.textContent = data.error || labels.something_wrong;
        box.hidden = false;
      }
    } catch (_) {
      box.textContent = labels.something_wrong;
      box.hidden = false;
    } finally {
      btn.disabled = false;
      btn.textContent = labels.translate;
    }
  });
})();
