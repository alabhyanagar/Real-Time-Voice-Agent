class VoiceCaptureProcessor extends AudioWorkletProcessor {
    constructor(options) {
        super();
        const procOptions = options.processorOptions || {};
        this.targetRate = procOptions.targetSampleRate || 16000;
        // sampleRate is a global provided by AudioWorkletGlobalScope
        this.sourceSampleRate = sampleRate || 16000;
        // Batch into 20ms frames (320 samples at 16kHz = 640 bytes) to maintain real-time performance while preventing rate-limit flooding
        this.chunkDurationMs = procOptions.chunkDurationMs || 20;
        this.chunkSamples = Math.floor(this.targetRate * (this.chunkDurationMs / 1000));
        this.buffer = [];
    }

    process(inputs) {
        const input = inputs[0] && inputs[0][0];
        if (!input || !input.length) return true;
        const ratio = this.sourceSampleRate / this.targetRate;
        for (let i = 0; i < input.length; i++) this.buffer.push(input[i]);

        while (Math.floor(this.buffer.length / ratio) >= this.chunkSamples) {
            const pcm = new Int16Array(this.chunkSamples);
            for (let i = 0; i < this.chunkSamples; i++) {
                const sourceIndex = Math.min(this.buffer.length - 1, Math.floor(i * ratio));
                const sample = Math.max(-1, Math.min(1, this.buffer[sourceIndex]));
                pcm[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
            }
            const consumedSourceSamples = Math.floor(this.chunkSamples * ratio);
            this.buffer = this.buffer.slice(consumedSourceSamples);
            this.port.postMessage(pcm.buffer, [pcm.buffer]);
        }
        return true;
    }
}
registerProcessor('voice-capture-processor', VoiceCaptureProcessor);
