import React, { useCallback, useEffect, useState } from 'react';
import { fetchLeaderboard, fetchMyPredictions, submitPrediction } from '../api.js';

const BUCKETS = [
  { id: '0-5', label: '0–5 runs', hint: 'Quiet over' },
  { id: '6-10', label: '6–10 runs', hint: 'Steady over' },
  { id: '11+', label: '11+ runs', hint: 'Big over' },
];

export default function PredictionsPanel({ matchId, token, refreshKey, currentCycle }) {
  const [openTarget, setOpenTarget] = useState(null);
  const [myPreds, setMyPreds] = useState([]);
  const [leaderboard, setLeaderboard] = useState([]);
  const [selectedBucket, setSelectedBucket] = useState('6-10');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const loadData = useCallback(async () => {
    try {
      const [meResp, lbResp] = await Promise.all([
        fetchMyPredictions(matchId, token),
        fetchLeaderboard(matchId),
      ]);
      setOpenTarget(meResp.open_target || lbResp.open_target || null);
      setMyPreds(meResp.predictions || []);
      setLeaderboard(lbResp.leaderboard || []);
    } catch (err) {
      setError(err.message);
    }
  }, [matchId, token]);

  useEffect(() => {
    loadData();
  }, [loadData, refreshKey, currentCycle]);

  const alreadyPredictedOpen =
    openTarget != null &&
    myPreds.some(
      (p) => p.innings === openTarget.innings && p.over === openTarget.over,
    );

  async function handleSubmit() {
    if (!openTarget) return;
    setError('');
    setNotice('');
    setSubmitting(true);
    try {
      await submitPrediction(
        matchId,
        {
          innings: openTarget.innings,
          over: openTarget.over,
          bucket: selectedBucket,
        },
        token,
      );
      setNotice(
        `Locked in "${selectedBucket}" for Innings ${openTarget.innings}, Over ${openTarget.over}!`,
      );
      await loadData();
    } catch (err) {
      setError(err.message);
      await loadData();
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="d-flex flex-column gap-3">
      {/* Prediction box */}
      <div className="border rounded-3 p-3 bg-light">
        <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
          <h2 className="h6 fw-bold mb-0">Predict the Next Over</h2>
          {openTarget ? (
            <span className="badge text-bg-success">
              Open: Inn {openTarget.innings}, Over {openTarget.over}
            </span>
          ) : (
            <span className="badge text-bg-secondary">All overs locked</span>
          )}
        </div>
        <p className="small text-secondary mb-3">
          Exact bucket = <strong>10 pts</strong> &middot; Adjacent bucket ={' '}
          <strong>3 pts</strong> &middot; Extras included &middot; Locks at first delivery.
        </p>

        {notice && (
          <div className="alert alert-success py-2 px-3 small mb-2" role="status">
            {notice}
          </div>
        )}
        {error && (
          <div className="alert alert-danger py-2 px-3 small mb-2" role="alert">
            {error}
          </div>
        )}

        <div className="row g-2 mb-3">
          {BUCKETS.map((b) => (
            <div key={b.id} className="col-4">
              <button
                type="button"
                className={`btn w-100 h-100 py-2 px-1 ${
                  selectedBucket === b.id ? 'kb-btn-primary' : 'btn-outline-secondary bg-white'
                }`}
                onClick={() => setSelectedBucket(b.id)}
                disabled={submitting || !openTarget || alreadyPredictedOpen}
              >
                <div className="fw-bold small">{b.label}</div>
                <div style={{ fontSize: '0.68rem', opacity: 0.85 }}>{b.hint}</div>
              </button>
            </div>
          ))}
        </div>

        <button
          type="button"
          className="btn kb-btn-primary w-100"
          onClick={handleSubmit}
          disabled={submitting || !openTarget || alreadyPredictedOpen}
        >
          {submitting
            ? 'Submitting...'
            : alreadyPredictedOpen
              ? `Predicted Inn ${openTarget.innings}, Over ${openTarget.over}`
              : openTarget
                ? `Submit prediction for Over ${openTarget.over}`
                : 'Waiting for next over...'}
        </button>
      </div>

      {/* My predictions */}
      <div>
        <h3 className="h6 fw-bold mb-2">Your Predictions (Cycle #{currentCycle})</h3>
        {myPreds.length === 0 ? (
          <div className="small text-secondary">No predictions yet in this cycle.</div>
        ) : (
          <div className="table-responsive">
            <table className="table table-sm align-middle mb-0 small">
              <thead>
                <tr>
                  <th>Over</th>
                  <th>Pick</th>
                  <th>Actual</th>
                  <th className="text-end">Pts</th>
                </tr>
              </thead>
              <tbody>
                {myPreds.map((p) => (
                  <tr key={p.id}>
                    <td>
                      Inn {p.innings}.{p.over}
                    </td>
                    <td>
                      <span className="badge text-bg-light border text-dark">{p.bucket}</span>
                    </td>
                    <td>
                      {p.scored ? `${p.actual_runs} (${p.actual_bucket})` : 'Pending'}
                    </td>
                    <td className="text-end fw-bold">
                      {p.scored ? `+${p.points}` : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Live leaderboard */}
      <div>
        <h3 className="h6 fw-bold mb-2">Live Leaderboard (Cycle #{currentCycle})</h3>
        {leaderboard.length === 0 ? (
          <div className="small text-secondary">
            Make a prediction to appear on the leaderboard!
          </div>
        ) : (
          <div className="table-responsive">
            <table className="table table-sm table-striped align-middle mb-0 small">
              <thead>
                <tr>
                  <th style={{ width: '48px' }}>#</th>
                  <th>Fan</th>
                  <th className="text-end">Picks</th>
                  <th className="text-end">Exact</th>
                  <th className="text-end">Pts</th>
                </tr>
              </thead>
              <tbody>
                {leaderboard.map((row) => (
                  <tr key={row.userId}>
                    <td className="fw-bold">{row.rank}</td>
                    <td>{row.name}</td>
                    <td className="text-end">{row.predictions}</td>
                    <td className="text-end">{row.exact}</td>
                    <td className="text-end fw-bold text-success">{row.points}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
