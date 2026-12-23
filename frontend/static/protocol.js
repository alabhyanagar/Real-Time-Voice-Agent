export class VoiceProtocol {
    constructor(sessionId = null) {
        this.sessionId = sessionId;
        this.turnId = crypto.randomUUID();
        this.sequence = 0;
        this.generationId = null;
    }

    ready(event) {
        this.sessionId = event.session_id;
        this.generationId = event.generation_id || null;
        this.sequence = 0;
    }

    accepts(event) {
        return !this.generationId || !event.generation_id || event.generation_id === this.generationId;
    }

    generationChanged(generationId) {
        if (generationId) this.generationId = generationId;
    }

    event(type, payload = {}) {
        if (!this.sessionId) return null;
        const msg = {
            type,
            protocol_version: '1.0',
            session_id: this.sessionId,
            turn_id: this.turnId,
            sequence: this.sequence++,
            ...payload,
        };
        // Omit generation_id for handshake, audio input, user text, and cancellation frames
        const unversionedTypes = ['hello', 'audio_format', 'ping', 'audio_frame', 'user_text', 'cancel', 'flush', 'client_metrics'];
        if (!unversionedTypes.includes(type) && this.generationId) {
            msg.generation_id = this.generationId;
        }
        return msg;
    }
}
