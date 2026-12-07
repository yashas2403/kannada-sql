/**
 * Google Cloud Translation API v2 Client
 * Connects directly from the browser using the user's Google Translate API key.
 */

window.GoogleTranslator = (function () {
    const ENDPOINT = 'https://translation.googleapis.com/language/translate/v2';

    async function translateText({ text, apiKey, source = 'auto', target = 'en' }) {
        const cleanText = (text || '').trim();
        if (!cleanText) {
            throw new Error('Input text is empty.');
        }
        const cleanKey = (apiKey || '').trim();
        if (!cleanKey) {
            throw new Error('Google Translate API key is required.');
        }

        const body = {
            q: cleanText,
            target,
            format: 'text',
        };
        if (source && source !== 'auto') {
            body.source = source;
        }

        const response = await fetch(`${ENDPOINT}?key=${encodeURIComponent(cleanKey)}`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify(body),
        });

        const data = await response.json().catch(() => ({}));

        if (!response.ok) {
            const msg =
                data?.error?.message ||
                `Google Translate API returned HTTP ${response.status}`;
            throw new Error(msg);
        }

        const translation = data?.data?.translations?.[0];
        if (!translation) {
            throw new Error('Unexpected response from Google Translate API.');
        }

        return {
            translatedText: translation.translatedText,
            detectedSourceLanguage: translation.detectedSourceLanguage || source,
        };
    }

    async function testConnection(apiKey) {
        return translateText({
            text: 'ನಮಸ್ಕಾರ',
            apiKey,
            source: 'kn',
            target: 'en',
        });
    }

    return {
        translateText,
        testConnection,
    };
})();
