import { useCallback, useEffect, useRef, useState } from 'react';

export type SpeechLang = 'en-IN' | 'hi-IN';

interface SpeechRecognitionAlternativeLike {
  transcript: string;
}

interface SpeechRecognitionResultLike {
  isFinal: boolean;
  0: SpeechRecognitionAlternativeLike;
}

interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: ArrayLike<SpeechRecognitionResultLike>;
}

interface SpeechRecognitionErrorEventLike {
  error: string;
}

interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((ev: SpeechRecognitionEventLike) => void) | null;
  onerror: ((ev: SpeechRecognitionErrorEventLike) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

function getSpeechRecognitionCtor(): SpeechRecognitionCtor | null {
  const w = window as unknown as Record<string, unknown>;
  return (w.SpeechRecognition || w.webkitSpeechRecognition || null) as SpeechRecognitionCtor | null;
}

export function sanitizeTextForSpeech(raw: string): string {
  return raw
    .replace(/\*\*(.+?)\*\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/Bearer\s+\S+/gi, '')
    .replace(/\s+/g, ' ')
    .trim();
}

export function useSpeech() {
  const sttSupported = typeof window !== 'undefined' && Boolean(getSpeechRecognitionCtor());
  const ttsSupported = typeof window !== 'undefined' && 'speechSynthesis' in window;

  const [speechLang, setSpeechLangState] = useState<SpeechLang>(() => {
    const saved = typeof window !== 'undefined' ? localStorage.getItem('twiggy_speech_lang') : null;
    return saved === 'hi-IN' ? 'hi-IN' : 'en-IN';
  });
  const [autoSpeak, setAutoSpeakState] = useState<boolean>(() => {
    return typeof window !== 'undefined' && localStorage.getItem('twiggy_auto_speak') === 'true';
  });

  const [listening, setListening] = useState(false);
  const [interimTranscript, setInterimTranscript] = useState('');
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [speakingId, setSpeakingId] = useState<string | null>(null);

  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const silenceTimerRef = useRef<number | null>(null);

  const setSpeechLang = useCallback((lang: SpeechLang) => {
    setSpeechLangState(lang);
    localStorage.setItem('twiggy_speech_lang', lang);
  }, []);

  const setAutoSpeak = useCallback((enabled: boolean) => {
    setAutoSpeakState(enabled);
    localStorage.setItem('twiggy_auto_speak', String(enabled));
  }, []);

  const clearSilenceTimer = useCallback(() => {
    if (silenceTimerRef.current !== null) {
      window.clearTimeout(silenceTimerRef.current);
      silenceTimerRef.current = null;
    }
  }, []);

  const stopSpeaking = useCallback(() => {
    if (ttsSupported) {
      window.speechSynthesis.cancel();
    }
    setSpeakingId(null);
  }, [ttsSupported]);

  const speak = useCallback(
    (messageId: string, rawText: string) => {
      if (!ttsSupported) {
        setVoiceError('Text-to-speech is not supported in this browser.');
        return;
      }
      const clean = sanitizeTextForSpeech(rawText);
      if (!clean) return;

      // Prevent overlapping speech
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(clean);
      utterance.lang = speechLang;
      const voices = window.speechSynthesis.getVoices ? window.speechSynthesis.getVoices() : [];
      const langPrefix = speechLang.split('-')[0].toLowerCase();
      const exactVoice =
        voices.find((v) => v.lang.toLowerCase() === speechLang.toLowerCase()) ||
        voices.find((v) => v.lang.toLowerCase().startsWith(langPrefix));
      if (exactVoice) {
        utterance.voice = exactVoice;
      }
      utterance.onend = () => setSpeakingId((cur) => (cur === messageId ? null : cur));
      utterance.onerror = () => setSpeakingId((cur) => (cur === messageId ? null : cur));
      setSpeakingId(messageId);
      window.speechSynthesis.speak(utterance);
    },
    [speechLang, ttsSupported]
  );

  const stopListening = useCallback(() => {
    clearSilenceTimer();
    try {
      recognitionRef.current?.stop();
    } catch {
      // Ignore already stopped
    }
    setListening(false);
    setInterimTranscript('');
  }, [clearSilenceTimer]);

  const startListening = useCallback(
    (onFinalTranscript: (text: string) => void) => {
      setVoiceError(null);
      const Ctor = getSpeechRecognitionCtor();
      if (!Ctor) {
        setVoiceError('Voice input is not supported in this browser. Please type your message.');
        return;
      }

      // Stop playback when microphone starts
      stopSpeaking();

      if (recognitionRef.current) {
        try {
          recognitionRef.current.abort();
        } catch {
          // Ignore
        }
      }

      const rec = new Ctor();
      rec.lang = speechLang;
      rec.interimResults = true;
      rec.continuous = false;
      recognitionRef.current = rec;

      const resetSilenceTimeout = () => {
        clearSilenceTimer();
        silenceTimerRef.current = window.setTimeout(() => {
          setVoiceError('No speech detected (silence timeout).');
          stopListening();
        }, 8000);
      };

      rec.onresult = (ev) => {
        resetSilenceTimeout();
        let interim = '';
        let finalChunk = '';
        for (let i = ev.resultIndex; i < ev.results.length; i += 1) {
          const res = ev.results[i];
          const t = res[0]?.transcript || '';
          if (res.isFinal) {
            finalChunk += t + ' ';
          } else {
            interim += t;
          }
        }
        setInterimTranscript(interim.trim());
        if (finalChunk.trim()) {
          onFinalTranscript(finalChunk.trim());
          setInterimTranscript('');
        }
      };

      rec.onerror = (ev) => {
        clearSilenceTimer();
        setListening(false);
        setInterimTranscript('');
        if (ev.error === 'not-allowed' || ev.error === 'service-not-allowed') {
          setVoiceError('Microphone permission denied. Please allow microphone access in your browser.');
        } else if (ev.error === 'no-speech') {
          setVoiceError('No speech detected. Please try speaking again.');
        } else if (ev.error === 'audio-capture') {
          setVoiceError('No microphone detected on this device.');
        } else {
          setVoiceError(`Voice recognition error: ${ev.error}`);
        }
      };

      rec.onend = () => {
        clearSilenceTimer();
        setListening(false);
        setInterimTranscript('');
      };

      try {
        rec.start();
        setListening(true);
        resetSilenceTimeout();
      } catch {
        setListening(false);
        setVoiceError('Could not start microphone recognition.');
      }
    },
    [clearSilenceTimer, speechLang, stopListening, stopSpeaking]
  );

  useEffect(() => {
    return () => {
      clearSilenceTimer();
      try {
        recognitionRef.current?.abort();
      } catch {
        // Ignore
      }
      if (ttsSupported) {
        window.speechSynthesis.cancel();
      }
    };
  }, [clearSilenceTimer, ttsSupported]);

  return {
    sttSupported,
    ttsSupported,
    speechLang,
    setSpeechLang,
    autoSpeak,
    setAutoSpeak,
    listening,
    interimTranscript,
    voiceError,
    setVoiceError,
    speakingId,
    startListening,
    stopListening,
    speak,
    stopSpeaking,
  };
}
