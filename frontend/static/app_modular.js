import { AudioClient } from '/static/audio-client.js';
import { VoiceProtocol } from '/static/protocol.js';
import { SessionState } from '/static/session-state.js';
import { TelemetryPanel } from '/static/telemetry.js';

const $ = (id) => document.getElementById(id);
const toggleButton = $('toggle-btn');
const stopSpeakingButton = $('stop-speaking-btn');
const muteButton = $('mute-btn');
const deviceSelect = $('device-select');
const statusDot = $('status-dot');
const statusText = $('status-text');
const agentState = $('agent-state');
const glow = $('glow-effect');
const transcriptLog = $('transcript-log');
const toolLog = $('tool-log');
const citationLog = $('citation-log');
const errorBanner = $('error-banner');
const privacyIndicator = $('privacy-indicator');
const liveAnnouncement = $('live-announcement');
const capabilitiesStrip = $('capabilities-strip');
const activeToolsCount = $('active-tools-count');
const textPromptForm = $('text-prompt-form');
const textPromptInput = $('text-prompt-input');
const ragFileInput = $('rag-file-input');
const ragUploadBtn = $('rag-upload-btn');
const ragDocList = $('rag-doc-list');
const ragStatus = $('rag-status');
const telemetry = new TelemetryPanel($('telemetry-values'));
const state = new SessionState();
const audio = new AudioClient({ onFrame: sendAudioFrame, onTrackEvent: handleMicTrackEvent });

let socket = null;
let protocol = null;
let reconnectTimer = null;
let reconnectAttempt = 0;
let currentTranscript = null;
let currentResponse = null;
let pendingTextQueue = [];
let toolCallCounter = 0;
let micDesired = false;
// Only force an exact deviceId after the user explicitly picks a mic.
// Defaulting to the first enumerated device can select a silent input
// (line-in, virtual device, muted Realtek) instead of the system default.
let explicitDeviceId = '';
let silentSinceMs = null;
let silenceWarned = false;
let micWarningShown = false;
const SILENCE_WARN_AFTER_MS = 3000;
const SILENCE_RMS_THRESHOLD = 0.0005;
const uploadedDocs = [];

toggleButton?.addEventListener('click', () => (state.connected ? disconnect(true) : connect({ withMic: true })));

stopSpeakingButton?.addEventListener('click', () => {
    audio.flush();
    if (socket?.readyState === WebSocket.OPEN) {
        send('cancel', { reason: 'user_cancel' });
    }
});

muteButton?.addEventListener('click', () => {
    const muted = muteButton.getAttribute('aria-pressed') !== 'true';
    audio.setMuted(muted);
    muteButton.setAttribute('aria-pressed', String(muted));
    muteButton.textContent = muted ? 'Unmute microphone' : 'Mute microphone';
    privacyIndicator.textContent = muted ? 'Microphone muted' : 'Microphone active • audio streams to the assistant';
});

deviceSelect?.addEventListener('change', async () => {
    explicitDeviceId = deviceSelect.value || '';
    resetSilenceMonitor();
    if (!state.connected) return;
    try {
        await audio.start(explicitDeviceId);
        reportMicDiagnostics('device_switch');
    } catch (error) {
        showError(`Could not switch microphone: ${error.message}`);
    }
});

textPromptForm?.addEventListener('submit', async (event) => {
    event.preventDefault();
    const text = (textPromptInput?.value || '').trim();
    if (!text) return;
    textPromptInput.value = '';
    await sendTextPrompt(text);
});

document.querySelectorAll('[data-demo-prompt]').forEach((button) => {
    button.addEventListener('click', async () => {
        const prompt = button.getAttribute('data-demo-prompt');
        if (prompt) await sendTextPrompt(prompt);
    });
});

async function sendTextPrompt(text) {
    clearError();
    await audio.ensurePlayback();
    if (!socket || socket.readyState !== WebSocket.OPEN) {
        pendingTextQueue.push(text);
        await connect({ withMic: false });
        return;
    }
    send('user_text', { text });
}

async function populateDevices() {
    if (!deviceSelect) return;
    const devices = await audio.devices();
    deviceSelect.replaceChildren();
    const defaultOption = document.createElement('option');
    defaultOption.value = '';
    defaultOption.textContent = 'System default microphone';
    deviceSelect.appendChild(defaultOption);
    devices
        .filter((device) => device.deviceId && device.deviceId !== 'default')
        .forEach((device, index) => {
            const option = document.createElement('option');
            option.value = device.deviceId;
            option.textContent = device.label || `Microphone ${index + 1}`;
            deviceSelect.appendChild(option);
        });
    // Keep the user's explicit choice; otherwise stay on system default
    // rather than silently adopting the first enumerated device.
    deviceSelect.value = explicitDeviceId;
    if (deviceSelect.value !== explicitDeviceId) {
        explicitDeviceId = '';
        deviceSelect.value = '';
    }
}

async function connect({ withMic = true } = {}) {
    micDesired = withMic;
    if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
        return;
    }
    state.intentionalStop = false;
    clearError();
    setStatus('Connecting…', 'connecting');
    let micActive = false;
    try {
        if (withMic) {
            try {
                resetSilenceMonitor();
                await audio.start(explicitDeviceId);
                await populateDevices();
                micActive = true;
            } catch (micErr) {
                await audio.ensurePlayback();
                showError(`Microphone unavailable (${micErr.message}); connected in text + audio playback mode.`);
            }
        } else {
            await audio.ensurePlayback();
        }
        const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
        const host = window.location.host || 'localhost:8000';
        const query = state.reconnectId ? `?session_id=${encodeURIComponent(state.reconnectId)}` : '';
        socket = new WebSocket(`${scheme}://${host}/api/v1/ws/audio${query}`);
        socket.binaryType = 'arraybuffer';
        socket.onopen = () => {
            state.connected = true;
            reconnectAttempt = 0;
            setStatus('Connected', 'connected');
            toggleButton.textContent = 'End Session';
            toggleButton.classList.remove('bg-cyan-500', 'hover:bg-cyan-400', 'text-slate-950');
            toggleButton.classList.add('bg-rose-600', 'hover:bg-rose-500', 'text-white');
            liveAnnouncement.textContent = 'Voice session connected';
            privacyIndicator.textContent = micActive
                ? 'Microphone active • audio streams to the assistant'
                : 'Text + speaker mode • mic inactive';
        };
        socket.onmessage = (event) => {
            if (typeof event.data !== 'string') {
                audio.enqueue(event.data);
                return;
            }
            try {
                handleServerMessage(JSON.parse(event.data));
            } catch (error) {
                showError(`Invalid server message: ${error.message}`);
            }
        };
        socket.onerror = () => showError('The voice connection encountered a network error.');
        socket.onclose = () => {
            state.connected = false;
            audio.stop();
            privacyIndicator.textContent = 'Microphone inactive';
            toggleButton.textContent = 'Start Session';
            toggleButton.classList.remove('bg-rose-600', 'hover:bg-rose-500', 'text-white');
            toggleButton.classList.add('bg-cyan-500', 'hover:bg-cyan-400', 'text-slate-950');
            if (!state.intentionalStop) {
                scheduleReconnect();
            } else {
                setStatus('Disconnected', 'disconnected');
            }
        };
    } catch (error) {
        audio.stop();
        showError(`Could not connect: ${error.message}`);
        scheduleReconnect();
    }
}

function scheduleReconnect() {
    if (state.intentionalStop || reconnectTimer) return;
    const delay = Math.min(30_000, 1_000 * (2 ** reconnectAttempt++));
    setStatus(`Reconnecting in ${Math.ceil(delay / 1000)}s…`, 'connecting');
    reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        connect({ withMic: micDesired });
    }, delay);
}

function disconnect(intentional = false) {
    if (intentional) micDesired = false;
    state.intentionalStop = intentional;
    if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
    }
    socket?.close();
    socket = null;
    state.connected = false;
    pendingTextQueue = [];
    audio.stop();
    setStatus('Disconnected', 'disconnected');
    setVisualState('idle');
    toggleButton.textContent = 'Start Session';
    toggleButton.classList.remove('bg-rose-600', 'hover:bg-rose-500', 'text-white');
    toggleButton.classList.add('bg-cyan-500', 'hover:bg-cyan-400', 'text-slate-950');
}

function frameRms(buffer) {
    const samples = new Int16Array(buffer);
    if (!samples.length) return 0;
    let sum = 0;
    for (let i = 0; i < samples.length; i++) {
        const v = samples[i] / 32768;
        sum += v * v;
    }
    return Math.sqrt(sum / samples.length);
}

function resetSilenceMonitor() {
    silentSinceMs = null;
    silenceWarned = false;
    if (micWarningShown) {
        micWarningShown = false;
        clearError();
    }
}

function reportMicDiagnostics(reason, extra = {}) {
    const metrics = { mic_event: reason, ...audio.trackDiagnostics(), ...extra };
    console.info('[mic] diagnostic', metrics);
    // client_metrics is part of the existing protocol; server logs it.
    send('client_metrics', { metrics });
}

function handleMicTrackEvent(kind, diagnostics) {
    console.warn('[mic] track event', kind, diagnostics);
    reportMicDiagnostics(`track_${kind}`);
    if (kind === 'muted' || kind === 'ended') {
        showMicWarning(
            `Microphone ${kind === 'muted' ? 'is muted' : 'stopped'} (${diagnostics.mic_track_label}). ` +
            'Unmute it in Windows sound settings / the browser, or pick another mic from the Mic dropdown.'
        );
    } else if (kind === 'unmuted') {
        resetSilenceMonitor();
    }
}

function showMicWarning(message) {
    micWarningShown = true;
    errorBanner.textContent = message;
    errorBanner.hidden = false;
    privacyIndicator.textContent = 'Microphone silent — check selected mic / mute';
    liveAnnouncement.textContent = message;
}

function monitorSilence(buffer) {
    if (!micDesired || audio.muted) {
        silentSinceMs = null;
        return;
    }
    const rms = frameRms(buffer);
    if (rms >= SILENCE_RMS_THRESHOLD) {
        if (micWarningShown) {
            console.info('[mic] audio signal detected again, rms=', rms.toFixed(4));
            privacyIndicator.textContent = 'Microphone active • audio streams to the assistant';
        }
        resetSilenceMonitor();
        return;
    }
    const now = performance.now();
    if (silentSinceMs === null) silentSinceMs = now;
    if (!silenceWarned && now - silentSinceMs >= SILENCE_WARN_AFTER_MS) {
        silenceWarned = true;
        const diag = audio.trackDiagnostics();
        const alternatives = Math.max(0, (deviceSelect?.options.length || 1) - 1);
        reportMicDiagnostics('silence_detected', { mic_silent_ms: Math.round(now - silentSinceMs), mic_rms: Number(rms.toFixed(6)) });
        showMicWarning(
            `No sound is coming from the microphone "${diag.mic_track_label}" — the assistant hears silence. ` +
            'Check that this is the right mic in the Mic dropdown' +
            (alternatives > 1 ? ` (${alternatives} inputs available — try another one)` : '') +
            ', that it is not muted in Windows sound settings or the browser tab, and that the correct input device is selected in Windows.'
        );
    }
}

function sendAudioFrame(buffer, frameIndex) {
    monitorSilence(buffer);
    if (!protocol || !socket || socket.readyState !== WebSocket.OPEN || socket.bufferedAmount > 256 * 1024) return;
    send('audio_frame', { byte_length: buffer.byteLength, frame_index: frameIndex });
    socket.send(buffer);
}

function send(type, payload = {}) {
    const event = protocol?.event(type, payload);
    if (event && socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(event));
}

function handleServerMessage(data) {
    if (data.type === 'ready') {
        protocol = new VoiceProtocol(data.session_id);
        protocol.ready(data);
        // Only claim a resume when we held a prior session handle and
        // the server adopted it; a brand-new session is not a resume.
        const priorSessionId = state.reconnectId;
        state.saveServerSession(data.session_id);
        const resumeToken = priorSessionId && priorSessionId === data.session_id ? priorSessionId : undefined;
        send('hello', { client_name: 'web', client_version: '2.0.0', resume_token: resumeToken });
        send('audio_format', { format: data.audio_format });
        if (micDesired) reportMicDiagnostics('session_start');
        while (pendingTextQueue.length > 0) {
            const queued = pendingTextQueue.shift();
            send('user_text', { text: queued });
        }
        return;
    }
    if (data.type === 'audio_flush') {
        protocol?.generationChanged(data.generation_id);
        audio.flush();
        currentResponse = null;
        currentTranscript = null;
        setVisualState('interrupted');
        return;
    }
    if (data.type === 'hello_ack') {
        if (data.resumed) setStatus('Session resumed', 'connected');
        return;
    }
    if (protocol && !protocol.accepts(data)) return;
    if (data.type === 'state') {
        state.setState(data.state);
        setVisualState(data.state);
        return;
    }
    if (data.type === 'transcript') {
        renderTranscript(data.text, data.is_final);
        return;
    }
    if (data.type === 'response_text_delta') {
        renderResponse(data.text, data.is_final);
        return;
    }
    if (data.type === 'tool_status') {
        renderToolStatus(data);
        return;
    }
    if (data.type === 'tool_confirmation') {
        showConfirmation(data);
        return;
    }
    if (data.type === 'ui_card' && data.card_type === 'citations') {
        renderCitations(data.payload?.citations || []);
        return;
    }
    if (data.type === 'telemetry') {
        telemetry.update(data.measurements);
        return;
    }
    if (data.type === 'error') {
        showError(data.message || 'The server reported an error.');
    }
}

function setStatus(text, kind) {
    statusText.textContent = text;
    statusDot.className = `w-3 h-3 rounded-full ${kind === 'connected' ? 'bg-emerald-500' : kind === 'connecting' ? 'bg-amber-400 animate-pulse' : 'bg-red-500'}`;
}

function setVisualState(value) {
    const normalized = String(value || 'idle').toLowerCase();
    const labels = {
        idle: 'Idle',
        listening: 'Listening',
        processing: 'Processing',
        speaking: 'Speaking',
        cancelling: 'Cancelling',
        interrupted: 'Interrupted',
        error: 'Error',
    };
    agentState.textContent = labels[normalized] || normalized;
    liveAnnouncement.textContent = `Assistant state: ${labels[normalized] || normalized}`;
    glow.className = 'absolute inset-0 rounded-full transition-all duration-300';
    const colors = {
        listening: ['bg-cyan-500/20', 'opacity-100', 'animate-pulse'],
        processing: ['bg-amber-500/25', 'opacity-100', 'animate-ping'],
        speaking: ['bg-emerald-500/25', 'opacity-100', 'animate-pulse'],
        interrupted: ['bg-rose-500/30', 'opacity-100'],
    };
    glow.classList.add(...(colors[normalized] || ['opacity-0']));
}

function clearPlaceholder() {
    transcriptLog.querySelector('p.italic')?.remove();
}

function scrollTranscriptToBottom() {
    requestAnimationFrame(() => {
        if (transcriptLog) transcriptLog.scrollTop = transcriptLog.scrollHeight;
        if (transcriptLog?.parentElement) transcriptLog.parentElement.scrollTop = transcriptLog.parentElement.scrollHeight;
    });
}

function renderTranscript(text, final) {
    clearPlaceholder();
    currentTranscript ||= Object.assign(document.createElement('p'), { className: 'text-slate-200 bg-slate-800/50 rounded-lg px-3 py-1.5' });
    if (!currentTranscript.parentNode) transcriptLog.appendChild(currentTranscript);
    currentTranscript.textContent = `You: ${text}`;
    if (final) {
        currentTranscript.className = 'text-slate-200 bg-slate-800/60 rounded-lg px-3 py-1.5';
        currentTranscript = null;
    }
    scrollTranscriptToBottom();
}

function renderResponse(text, final) {
    clearPlaceholder();
    currentResponse ||= Object.assign(document.createElement('p'), { className: 'text-cyan-300 font-medium pl-3 border-l-2 border-cyan-500/60 py-1' });
    if (!currentResponse.parentNode) transcriptLog.appendChild(currentResponse);
    // Final delta is an empty terminator when text was streamed; a
    // non-empty final (e.g. tool confirmation) replaces the buffer.
    currentResponse.dataset.text = final ? (text || currentResponse.dataset.text || '') : `${currentResponse.dataset.text || ''}${text}`;
    currentResponse.textContent = `Agent: ${currentResponse.dataset.text}`;
    if (final) currentResponse = null;
    scrollTranscriptToBottom();
}

function renderToolStatus(data) {
    if (!toolLog) return;
    toolLog.querySelector('p.italic')?.remove();
    const badgeColor = data.status === 'completed'
        ? 'text-emerald-300 border-emerald-800/60 bg-emerald-950/40'
        : data.status === 'failed'
            ? 'text-rose-300 border-rose-800/60 bg-rose-950/40'
            : 'text-amber-200 border-amber-800/60 bg-amber-950/30';
    const key = `tool-row-${data.turn_id || 't'}-${data.tool_name}`;
    let item = document.getElementById(key);
    if (!item) {
        toolCallCounter += 1;
        item = document.createElement('div');
        item.id = key;
        toolLog.prepend(item);
    }
    item.className = `px-2.5 py-1.5 rounded-lg border text-xs ${badgeColor}`;
    item.textContent = `${data.tool_name} • ${data.status}${data.detail ? ` — ${data.detail}` : ''}`;
}

function renderCitations(citations) {
    if (!citationLog) return;
    citationLog.replaceChildren(...citations.map((citation) => {
        const item = document.createElement('div');
        item.className = 'p-2 rounded-lg bg-slate-800/60 border border-slate-700/60 text-xs';
        if (citation.url) {
            const link = document.createElement('a');
            link.href = citation.url;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
            link.className = 'font-semibold text-blue-400 hover:text-blue-300 underline block truncate';
            link.textContent = `[${citation.citation_id}] ${citation.title || citation.source || citation.url}`;
            item.appendChild(link);
            if (citation.snippet) {
                const snip = document.createElement('div');
                snip.className = 'text-slate-400 text-[11px] mt-1 line-clamp-2';
                snip.textContent = citation.snippet;
                item.appendChild(snip);
            }
        } else {
            item.textContent = `[${citation.citation_id}] ${citation.filename || citation.source_id || 'Document'}`;
        }
        return item;
    }));
}

const confirmationModal = document.getElementById('confirmation-modal');
const confirmationPrompt = document.getElementById('confirmation-prompt');
const confirmationTool = document.getElementById('confirmation-tool');
const confirmationDetails = document.getElementById('confirmation-details');
const confirmApproveBtn = document.getElementById('confirm-approve-btn');
const confirmRejectBtn = document.getElementById('confirm-reject-btn');

function showConfirmation(data) {
    const detailLines = (data.details || []).map((d) => `${d.label}: ${d.value}`);
    if (!confirmationModal) {
        const approved = window.confirm(`${data.prompt}\n\n${detailLines.join('\n')}\n\nTool: ${data.tool_name}`);
        send('tool_confirmation_response', { confirmation_id: data.confirmation_id, approved });
        return;
    }
    if (confirmationPrompt) confirmationPrompt.textContent = data.action ? `${data.action}?` : (data.prompt || 'Please confirm execution of this action.');
    if (confirmationDetails) {
        confirmationDetails.replaceChildren(...(data.details || []).map((d) => {
            const row = document.createElement('div');
            row.className = 'flex gap-2';
            const label = document.createElement('dt');
            label.className = 'text-slate-400 shrink-0 font-semibold';
            label.textContent = `${d.label}:`;
            const value = document.createElement('dd');
            value.className = 'text-slate-200 break-words min-w-0';
            value.textContent = d.value;
            row.append(label, value);
            return row;
        }));
        confirmationDetails.hidden = !(data.details || []).length;
    }
    if (confirmationTool) confirmationTool.textContent = data.tool_name || 'external action';
    confirmationModal.hidden = false;
    confirmationModal.classList.remove('hidden');
    confirmationModal.classList.add('flex');
    confirmApproveBtn?.focus();

    const onKeyDown = (event) => {
        if (event.key === 'Escape') {
            reject();
        }
    };

    const cleanup = () => {
        confirmationModal.hidden = true;
        confirmationModal.classList.add('hidden');
        confirmationModal.classList.remove('flex');
        if (confirmApproveBtn) confirmApproveBtn.onclick = null;
        if (confirmRejectBtn) confirmRejectBtn.onclick = null;
        window.removeEventListener('keydown', onKeyDown);
    };

    const approve = () => {
        cleanup();
        send('tool_confirmation_response', { confirmation_id: data.confirmation_id, approved: true });
    };

    const reject = () => {
        cleanup();
        send('tool_confirmation_response', { confirmation_id: data.confirmation_id, approved: false });
    };

    window.addEventListener('keydown', onKeyDown);
    if (confirmApproveBtn) confirmApproveBtn.onclick = approve;
    if (confirmRejectBtn) confirmRejectBtn.onclick = reject;
}

function showError(message) {
    errorBanner.textContent = message;
    errorBanner.hidden = false;
    setVisualState('error');
    liveAnnouncement.textContent = message;
}

function clearError() {
    errorBanner.hidden = true;
    errorBanner.textContent = '';
    telemetry.reset();
}

// Capabilities & Google Workspace status
async function loadCapabilities() {
    try {
        const resp = await fetch('/api/v1/capabilities');
        if (!resp.ok) return;
        const cap = await resp.json();
        if (capabilitiesStrip) {
            const pills = [
                cap.llm_configured === false ? 'LLM: not configured' : `LLM: ${cap.llm_model || cap.llm_provider}`,
                ...(cap.stt_configured === false ? ['Voice input: not configured'] : []),
                ...(cap.tts_configured === false ? ['Voice output: text only'] : []),
                `Tools: ${cap.tools_enabled ? `${cap.active_tools.length} active` : 'off'}`,
                `Search: ${cap.web_search_mode === 'brave' ? 'Brave' : cap.web_search_mode === 'serper_google' ? 'Serper + Google' : 'DuckDuckGo'}`,
            ];
            capabilitiesStrip.replaceChildren(...pills.map((label) => {
                const span = document.createElement('span');
                span.className = 'px-2 py-0.5 rounded bg-slate-900 border border-slate-800 text-slate-300';
                span.textContent = label;
                return span;
            }));
        }
        if (activeToolsCount) {
            activeToolsCount.textContent = cap.tools_enabled ? `${cap.active_tools.length} tools ready` : 'Tools disabled';
        }
    } catch (_) {
        // Non-fatal in offline UI tests
    }
}

const googleConnectBtn = document.getElementById('google-connect-btn');
const googleDisconnectBtn = document.getElementById('google-disconnect-btn');
const googleStatusText = document.getElementById('google-status');
const exportTranscriptBtn = document.getElementById('export-transcript-btn');
const deleteDataBtn = document.getElementById('delete-data-btn');

let googleOAuthConfigured = false;

async function refreshGoogleStatus() {
    if (!googleStatusText) return;
    try {
        const resp = await fetch('/api/v1/oauth/google/status');
        if (!resp.ok) return;
        const data = await resp.json();
        googleOAuthConfigured = Boolean(data.configured);
        if (!data.configured) {
            googleStatusText.textContent = data.connected
                ? 'Status: Connected via access token (OAuth popup requires .env client ID/secret)'
                : 'Status: Add GOOGLE_OAUTH_CLIENT_ID & SECRET in .env to connect';
            return;
        }
        googleStatusText.textContent = data.connected
            ? `Status: Connected (${data.scopes.length} scopes)`
            : 'Status: Ready to connect for Gmail & Calendar';
    } catch (_) {
        // Ignore network errors on init
    }
}

window.addEventListener('message', (event) => {
    if (event.origin === window.location.origin && event.data?.type === 'google_oauth_connected') {
        refreshGoogleStatus();
    }
});

window.addEventListener('focus', () => {
    refreshGoogleStatus();
});

if (googleConnectBtn) {
    googleConnectBtn.addEventListener('click', () => {
        if (!googleOAuthConfigured) {
            showError('Google OAuth is not configured yet: add GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET, and GOOGLE_OAUTH_ENCRYPTION_KEY to .env and restart the server.');
            return;
        }
        const scopes = [
            'https://www.googleapis.com/auth/gmail.readonly',
            'https://www.googleapis.com/auth/calendar.readonly',
            'https://www.googleapis.com/auth/calendar.events',
            'https://www.googleapis.com/auth/gmail.send',
            'https://www.googleapis.com/auth/gmail.compose',
            'https://www.googleapis.com/auth/contacts.readonly',
            'https://www.googleapis.com/auth/contacts.other.readonly',
            'https://www.googleapis.com/auth/drive.metadata.readonly',
            'https://www.googleapis.com/auth/drive.readonly',
            'https://www.googleapis.com/auth/drive',
        ].join(' ');
        const popup = window.open(`/api/v1/oauth/google/start?scopes=${encodeURIComponent(scopes)}&redirect=true`, '_blank', 'width=520,height=680');
        if (popup) {
            const poll = setInterval(() => {
                if (popup.closed) {
                    clearInterval(poll);
                    refreshGoogleStatus();
                }
            }, 1000);
        }
    });
}

if (googleDisconnectBtn) {
    googleDisconnectBtn.addEventListener('click', async () => {
        try {
            const resp = await fetch('/api/v1/oauth/google/revoke', { method: 'POST' });
            if (resp.ok && googleStatusText) {
                googleStatusText.textContent = 'Status: Disconnected';
            }
        } catch (e) {
            console.error('Revoke failed', e);
        }
    });
}

// RAG document upload & delete
function renderRagDocs() {
    if (!ragDocList) return;
    if (uploadedDocs.length === 0) {
        ragDocList.innerHTML = '<p class="text-slate-500 italic">Upload a .txt, .md, or .json document to ask grounded questions.</p>';
        return;
    }
    ragDocList.replaceChildren(...uploadedDocs.map((doc) => {
        const row = document.createElement('div');
        row.className = 'flex items-center justify-between bg-slate-800/70 border border-slate-700/70 rounded-lg px-2.5 py-1';
        const label = document.createElement('span');
        label.className = 'truncate text-slate-200';
        label.textContent = `${doc.filename} (${doc.chunks ?? doc.chunks_added ?? '?'} chunks)`;
        const del = document.createElement('button');
        del.type = 'button';
        del.className = 'text-rose-300 hover:text-rose-200 ml-2 shrink-0';
        del.textContent = 'Remove';
        del.onclick = async () => {
            await fetch(`/api/v1/rag/documents/${encodeURIComponent(doc.source_id)}`, { method: 'DELETE' });
            await refreshRagDocs();
        };
        row.append(label, del);
        return row;
    }));
}

async function refreshRagDocs() {
    try {
        const resp = await fetch('/api/v1/rag/documents');
        if (!resp.ok) return;
        const data = await resp.json();
        uploadedDocs.length = 0;
        uploadedDocs.push(...(data.documents || []));
        renderRagDocs();
    } catch (e) { /* panel keeps last known list */ }
}
refreshRagDocs();

if (ragUploadBtn) {
    ragUploadBtn.addEventListener('click', async () => {
        const file = ragFileInput?.files?.[0];
        if (!file) {
            if (ragStatus) ragStatus.textContent = 'Pick a file first';
            return;
        }
        try {
            if (ragStatus) ragStatus.textContent = 'Indexing…';
            let payload;
            if (file.name.toLowerCase().endsWith('.pdf')) {
                const bytes = new Uint8Array(await file.arrayBuffer());
                let binary = '';
                for (let i = 0; i < bytes.length; i += 0x8000) {
                    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
                }
                payload = { filename: file.name, content_type: 'application/pdf', content_base64: btoa(binary) };
            } else {
                payload = { filename: file.name, text: await file.text() };
            }
            const resp = await fetch('/api/v1/rag/documents', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            if (!resp.ok) {
                const err = await resp.json().catch(() => ({}));
                throw new Error(err.detail || 'Upload failed');
            }
            const data = await resp.json();
            await refreshRagDocs();
            if (ragFileInput) ragFileInput.value = '';
            if (ragStatus) ragStatus.textContent = 'Indexed';
        } catch (err) {
            if (ragStatus) ragStatus.textContent = `Error: ${err.message}`;
        }
    });
}

if (exportTranscriptBtn) {
    exportTranscriptBtn.addEventListener('click', () => {
        const items = Array.from(transcriptLog?.children || []).map((el) => el.textContent.trim()).filter(Boolean);
        const dataStr = 'data:text/json;charset=utf-8,' + encodeURIComponent(JSON.stringify({
            exported_at: new Date().toISOString(),
            transcript: items,
        }, null, 2));
        const downloadAnchor = document.createElement('a');
        downloadAnchor.setAttribute('href', dataStr);
        downloadAnchor.setAttribute('download', `transcript-${Date.now()}.json`);
        document.body.appendChild(downloadAnchor);
        downloadAnchor.click();
        downloadAnchor.remove();
    });
}

if (deleteDataBtn) {
    deleteDataBtn.addEventListener('click', async () => {
        const sessionId = state.reconnectId;
        if (sessionId) {
            try {
                const resp = await fetch(`/api/v1/memory/${encodeURIComponent(sessionId)}/forget`, { method: 'POST' });
                if (!resp.ok) throw new Error(`Server returned ${resp.status}`);
            } catch (err) {
                // Do not claim the conversation was cleared when it was not.
                showError(`Could not clear conversation history: ${err.message}`);
                return;
            }
        }
        if (transcriptLog) {
            transcriptLog.innerHTML = '<p class="text-slate-500 italic">Conversation cleared.</p>';
        }
        if (citationLog) citationLog.innerHTML = '';
        if (toolLog) toolLog.innerHTML = '<p class="text-slate-500 italic">No tools invoked yet.</p>';
    });
}

loadCapabilities();
refreshGoogleStatus();
populateDevices().catch(() => {});
