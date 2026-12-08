/**
 * IndicTrans2 (AI4Bharat) Translation Client
 * Supports:
 *   1. Local / Custom IndicTrans2 REST API (e.g. http://localhost:8000/translate)
 *   2. Hugging Face Inference API (ai4bharat/indictrans2-indic-en-1B or dist-200M)
 */

window.IndicTrans2Client = (function () {
    const HF_BASE_URL = 'https://router.huggingface.co/hf-inference/models';

    function extractTranslatedText(data) {
        if (!data) return '';
        if (typeof data === 'string') return data;
        if (typeof data.translated_text === 'string') return data.translated_text;
        if (typeof data.translation === 'string') return data.translation;
        if (typeof data.translation_text === 'string') return data.translation_text;
        if (Array.isArray(data) && data[0]) {
            return (
                data[0].translation_text ||
                data[0].translated_text ||
                data[0].generated_text ||
                (typeof data[0] === 'string' ? data[0] : '')
            );
        }
        if (Array.isArray(data.translations) && data.translations[0]) {
            const first = data.translations[0];
            return typeof first === 'string'
                ? first
                : first.translated_text || first.translation_text || first.text || '';
        }
        if (Array.isArray(data.output) && data.output[0]) {
            const first = data.output[0];
            return typeof first === 'string'
                ? first
                : first.target || first.translated_text || '';
        }
        return '';
    }

    async function translateText({
        text,
        provider = 'local',
        endpointUrl = 'http://localhost:8000/translate',
        hfModel = 'ai4bharat/indictrans2-indic-en-1B',
        apiToken = '',
        srcLang = 'kan_Knda',
        tgtLang = 'eng_Latn',
    }) {
        const cleanText = (text || '').trim();
        if (!cleanText) {
            throw new Error('Input text is empty.');
        }

        const headers = {
            'Content-Type': 'application/json',
        };
        const cleanToken = (apiToken || '').trim();
        if (cleanToken) {
            headers['Authorization'] = `Bearer ${cleanToken}`;
        }

        let targetUrl = '';
        let payload = {};
        let usedProvider = provider;

        if (provider === 'huggingface') {
            if (!cleanToken) {
                throw new Error('Hugging Face API token is required for HF Inference API.');
            }
            targetUrl = `${HF_BASE_URL}/${hfModel}`;
            payload = {
                inputs: cleanText,
                parameters: {
                    src_lang: srcLang,
                    tgt_lang: tgtLang,
                },
            };
        } else {
            const cleanUrl = (endpointUrl || '').trim();
            if (!cleanUrl) {
                throw new Error('Translation endpoint URL is required.');
            }
            targetUrl = cleanUrl;
            payload = {
                text: cleanText,
                sentences: [cleanText],
                src_lang: srcLang,
                tgt_lang: tgtLang,
                provider: provider === 'local' ? 'auto' : provider,
            };
        }

        const response = await fetch(targetUrl, {
            method: 'POST',
            headers,
            body: JSON.stringify(payload),
        });

        const data = await response.json().catch(() => ({}));

        if (!response.ok) {
            const msg =
                data?.error?.message ||
                (typeof data?.error === 'string' ? data.error : '') ||
                data?.detail ||
                `Translation API returned HTTP ${response.status}`;
            throw new Error(msg);
        }

        const translatedText = extractTranslatedText(data);
        if (!translatedText) {
            throw new Error('Unexpected response format from translation API.');
        }

        return {
            translatedText: translatedText.trim(),
            srcLang,
            tgtLang,
            provider: data?.provider || usedProvider,
        };
    }

    async function testConnection(options) {
        return translateText({
            ...options,
            text: 'ನಮಸ್ಕಾರ',
            srcLang: options.srcLang || 'kan_Knda',
            tgtLang: options.tgtLang || 'eng_Latn',
        });
    }

    return {
        translateText,
        testConnection,
    };
})();
