import React, { useState } from 'react';
import { askMatch } from '../api.js';

const SUGGESTIONS = [
  'What is the current score?',
  'Who is the top scorer?',
  'What is the run rate?',
  'How many fours and sixes?',
  'What happened in the last over?',
  'Who will win?',
];

export default function AskPanel({ matchId, askFn = null }) {
  const [question, setQuestion] = useState('');
  const [history, setHistory] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  async function submitQuestion(rawText) {
    const q = (rawText ?? question).trim();
    if (!q) return;
    setError('');
    setLoading(true);
    try {
      const resp = askFn ? await askFn(q) : await askMatch(matchId, q);
      setHistory((prev) => [
        { id: Date.now(), question: q, answer: resp.answer },
        ...prev.slice(0, 14),
      ]);
      setQuestion('');
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  function handleSubmit(e) {
    e.preventDefault();
    submitQuestion(question);
  }

  return (
    <div className="d-flex flex-column gap-3">
      <div>
        <h2 className="h6 fw-bold mb-1">Ask the Match (AI + Verified Stats)</h2>
        <p className="small text-secondary mb-2">
          The AI only picks the question type — every number comes directly from MongoDB.
        </p>

        <div className="d-flex flex-wrap gap-1 mb-3">
          {SUGGESTIONS.map((s) => (
            <button
              key={s}
              type="button"
              className="btn btn-outline-secondary btn-sm rounded-pill"
              onClick={() => submitQuestion(s)}
              disabled={loading}
            >
              {s}
            </button>
          ))}
        </div>

        {error && (
          <div className="alert alert-danger py-2 px-3 small mb-2" role="alert">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="input-group">
          <label htmlFor="ask-input" className="visually-hidden">
            Ask a question about the match
          </label>
          <input
            id="ask-input"
            type="text"
            className="form-control"
            placeholder="Ask e.g. How many runs has Kohli scored?"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            maxLength={300}
            disabled={loading}
          />
          <button
            type="submit"
            className="btn kb-btn-primary"
            disabled={loading || !question.trim()}
          >
            {loading ? 'Asking...' : 'Ask'}
          </button>
        </form>
      </div>

      {history.length === 0 ? (
        <div className="small text-secondary text-center py-3">
          Tap a suggestion above or ask your own question.
        </div>
      ) : (
        <div className="d-flex flex-column gap-2">
          {history.map((item) => (
            <div key={item.id} className="border rounded-3 p-3 bg-light">
              <div className="small fw-bold text-dark mb-1">Q: {item.question}</div>
              <div className="small text-secondary">A: {item.answer}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
