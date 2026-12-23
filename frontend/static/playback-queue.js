class VoicePlaybackQueue {
    constructor(context, sampleRate = 16000) {
        this.context = context;
        this.sampleRate = sampleRate; // Target sample rate (server sends 16kHz)
        this.contextSampleRate = context.sampleRate; // Actual AudioContext sample rate
        this.sources = new Set();
        this.nextTime = context.currentTime;
        this.needsResample = this.contextSampleRate !== this.sampleRate;
    }

    stop() {
        for (const source of this.sources) { try { source.stop(); } catch (_) {} }
        this.sources.clear();
        this.nextTime = this.context.currentTime;
    }

    /**
     * Linear interpolation resampling for PCM data
     * @param {Int16Array} input - Input PCM samples at source rate
     * @param {number} sourceRate - Source sample rate
     * @param {number} targetRate - Target sample rate
     * @returns {Float32Array} - Resampled float samples at target rate
     */
    resample(input, sourceRate, targetRate) {
        if (sourceRate === targetRate) {
            // Convert to float32 without resampling
            const output = new Float32Array(input.length);
            for (let i = 0; i < input.length; i++) {
                output[i] = input[i] / 32768;
            }
            return output;
        }
        const ratio = sourceRate / targetRate;
        const outputLength = Math.round(input.length / ratio);
        const output = new Float32Array(outputLength);
        for (let i = 0; i < outputLength; i++) {
            const srcIndex = i * ratio;
            const srcIndexFloor = Math.floor(srcIndex);
            const frac = srcIndex - srcIndexFloor;
            if (srcIndexFloor + 1 < input.length) {
                const sample1 = input[srcIndexFloor] / 32768;
                const sample2 = input[srcIndexFloor + 1] / 32768;
                output[i] = sample1 + frac * (sample2 - sample1);
            } else if (srcIndexFloor < input.length) {
                output[i] = input[srcIndexFloor] / 32768;
            }
        }
        return output;
    }

    enqueue(arrayBuffer) {
        if (!arrayBuffer) return;
        const evenBytes = arrayBuffer.byteLength - (arrayBuffer.byteLength % 2);
        if (evenBytes <= 0) return;
        if (this.context.state === 'suspended') {
            this.context.resume().catch(() => {});
        }
        const pcm = new Int16Array(arrayBuffer, 0, evenBytes / 2);
        // Resample if needed (server sends 16kHz, context may be 44.1kHz or 48kHz)
        const channelData = this.needsResample 
            ? this.resample(pcm, this.sampleRate, this.contextSampleRate)
            : (() => { const f = new Float32Array(pcm.length); for (let i = 0; i < pcm.length; i++) f[i] = pcm[i] / 32768; return f; })();
        const buffer = this.context.createBuffer(1, channelData.length, this.contextSampleRate);
        buffer.getChannelData(0).set(channelData);
        const source = this.context.createBufferSource();
        source.buffer = buffer;
        source.connect(this.context.destination);
        source.onended = () => this.sources.delete(source);
        this.nextTime = Math.max(this.nextTime, this.context.currentTime);
        source.start(this.nextTime);
        this.nextTime += buffer.duration;
        this.sources.add(source);
    }
}
window.VoicePlaybackQueue = VoicePlaybackQueue;
