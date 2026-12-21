export class AudioClient {
    constructor({ onFrame, onSpeaking, onTrackEvent } = {}) {
        this.onFrame = onFrame;
        this.onSpeaking = onSpeaking;
        this.onTrackEvent = onTrackEvent;
        this.context = null;
        this.stream = null;
        this.source = null;
        this.processor = null;
        this.playback = null;
        this.frameIndex = 0;
        this.deviceId = '';
        this.muted = false;
    }

    async devices() {
        if (!navigator.mediaDevices?.enumerateDevices) return [];
        const devices = await navigator.mediaDevices.enumerateDevices();
        return devices.filter((device) => device.kind === 'audioinput');
    }

    async ensurePlayback() {
        const AudioContextClass = window.AudioContext || window.webkitAudioContext;
        if (!this.context) {
            // Use browser's native sample rate; the worklet will resample to 16kHz
            this.context = new AudioContextClass();
        }
        if (this.context.state === 'suspended') {
            await this.context.resume();
        }
        if (!this.playback && window.VoicePlaybackQueue) {
            // Server sends 16 kHz PCM; pass that rate so the queue resamples
            // to the context rate instead of playing ~3x too fast at 48 kHz.
            this.playback = new window.VoicePlaybackQueue(this.context, 16000);
        }
    }

    async start(deviceId = '') {
        this.stop();
        this.deviceId = deviceId || '';
        this.stream = await navigator.mediaDevices.getUserMedia({
            audio: {
                channelCount: 1,
                echoCancellation: true,
                noiseSuppression: true,
                autoGainControl: true,
                // No sampleRate constraint: forcing 16 kHz capture can make
                // Chrome hand back a silent stream on some Windows devices.
                // Capture at the device-native rate; the worklet resamples
                // to 16 kHz PCM for the server.
                ...(this.deviceId ? { deviceId: { exact: this.deviceId } } : {}),
            },
        });
        // Honour a mute chosen before (re)connect on the fresh track too,
        // and surface OS/browser-level mute or device loss immediately
        // instead of streaming exact-zero frames forever.
        this.stream.getAudioTracks().forEach((track) => {
            track.enabled = !this.muted;
            track.onmute = () => this.onTrackEvent?.('muted', this.trackDiagnostics());
            track.onunmute = () => this.onTrackEvent?.('unmuted', this.trackDiagnostics());
            track.onended = () => this.onTrackEvent?.('ended', this.trackDiagnostics());
        });
        console.info('[mic] capture started', this.trackDiagnostics());
        await this.ensurePlayback();
        this.source = this.context.createMediaStreamSource(this.stream);
        await this.context.audioWorklet.addModule('/static/audio-worklet.js');
        this.processor = new AudioWorkletNode(this.context, 'voice-capture-processor', {
            processorOptions: { targetSampleRate: 16000 },
        });
        this.processor.port.onmessage = (event) => {
            if (!this.onFrame || this.muted) return;
            this.onFrame(event.data, this.frameIndex++);
        };
        this.source.connect(this.processor);
        const silentGain = this.context.createGain();
        silentGain.gain.value = 0;
        this.processor.connect(silentGain);
        silentGain.connect(this.context.destination);
    }

    trackDiagnostics() {
        const track = this.stream?.getAudioTracks?.()[0];
        if (!track) return { mic_track_label: 'none' };
        const settings = track.getSettings ? track.getSettings() : {};
        return {
            mic_track_label: String(track.label || 'unknown').slice(0, 120),
            mic_track_muted: track.muted ? 1 : 0,
            mic_track_enabled: track.enabled ? 1 : 0,
            mic_track_ready_state: String(track.readyState || 'unknown'),
            mic_sample_rate: settings.sampleRate || 0,
            mic_channel_count: settings.channelCount || 0,
            mic_echo_cancellation: settings.echoCancellation ? 1 : 0,
            mic_noise_suppression: settings.noiseSuppression ? 1 : 0,
            mic_auto_gain_control: settings.autoGainControl ? 1 : 0,
        };
    }

    enqueue(buffer) {
        if (!this.playback) return;
        this.onSpeaking?.();
        this.playback.enqueue(buffer);
    }

    flush() {
        this.playback?.stop();
    }

    setMuted(value) {
        this.muted = value;
        this.stream?.getAudioTracks().forEach((track) => { track.enabled = !value; });
    }

    stop() {
        this.flush();
        this.processor?.disconnect();
        this.source?.disconnect();
        this.stream?.getTracks().forEach((track) => track.stop());
        this.context?.close();
        this.processor = null;
        this.source = null;
        this.stream = null;
        this.context = null;
        this.playback = null;
        this.frameIndex = 0;
    }
}
