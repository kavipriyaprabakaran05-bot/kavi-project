import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  askRealFixture,
  fetchChatHistory,
  fetchRealCommentary,
  fetchRealFixture,
  fetchRealLiveScores,
} from '../api.js';
import useVoiceCommentary from '../useVoiceCommentary.js';
import AskPanel from './AskPanel.jsx';
import ChatPanel from './ChatPanel.jsx';
import PredictionsPanel from './PredictionsPanel.jsx';

function realChipClass(ball) {
  if (ball.is_wicket) return 'kb-ball-chip kb-ball-chip--wicket';
  if (ball.six) return 'kb-ball-chip kb-ball-chip--six';
  if (ball.four) return 'kb-ball-chip kb-ball-chip--four';
  const name = (ball.score_name || '').toLowerCase();
  if (name.includes('wide') || name.includes('no ball') || name.includes('bye')) {
    return 'kb-ball-chip kb-ball-chip--extra';
  }
  return 'kb-ball-chip';
}

function realChipLabel(ball) {
  if (ball.is_wicket) return 'W';
  if (ball.six) return '6';
  if (ball.four) return '4';
  const name = (ball.score_name || '').toLowerCase();
  if (name.includes('wide')) return 'WD';
  if (name.includes('no ball')) return 'NB';
  if (name.includes('leg bye')) return `${ball.runs}LB`;
  if (name.includes('bye')) return `${ball.runs}B`;
  return String(ball.runs ?? 0);
}

function buildWsUrl(matchId) {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${window.location.host}/ws?matchId=${encodeURIComponent(matchId)}`;
}

export default function RealMatches({ user, token }) {
  const [matches, setMatches] = useState([]);
  const [configured, setConfigured] = useState(true);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [commentary, setCommentary] = useState({});
  const [chatMessages, setChatMessages] = useState([]);
  const [activeTab, setActiveTab] = useState('feed'); // 'feed' | 'scorecard' | 'predict' | 'ask' | 'chat'
  const [refreshTick, setRefreshTick] = useState(0);
  const [loadingList, setLoadingList] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [loadingCommentary, setLoadingCommentary] = useState(false);
  const [error, setError] = useState('');

  const voice = useVoiceCommentary();
  const voiceEnabledRef = useRef(false);
  const voiceSpeakRef = useRef(voice.speak);
  const lastSpokenBallIdRef = useRef(null);
  const seenChatIdsRef = useRef(new Set());

  useEffect(() => {
    voiceEnabledRef.current = voice.enabled;
    voiceSpeakRef.current = voice.speak;
  }, [voice.enabled, voice.speak]);

  const chatMatchId = selectedId ? `real-${selectedId}` : null;

  const mergeChatMessage = useCallback((incoming) => {
    if (!incoming || !incoming.id) return;
    if (seenChatIdsRef.current.has(incoming.id)) return;
    seenChatIdsRef.current.add(incoming.id);
    setChatMessages((prev) => [...prev.slice(-99), incoming]);
  }, []);

  const loadList = useCallback(async () => {
    try {
      const resp = await fetchRealLiveScores();
      setConfigured(resp.configured !== false);
      const list = resp.matches || [];
      setMatches(list);
      setError('');
      setSelectedId((prev) => prev || (list[0]?.id ?? null));
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingList(false);
    }
  }, []);

  const loadCommentary = useCallback(
    async (fixtureId, { speakLatest = false } = {}) => {
      if (!fixtureId) return;
      setLoadingCommentary(true);
      try {
        const resp = await fetchRealCommentary(fixtureId, 8);
        const map = resp.commentary || {};
        setCommentary((prev) => ({ ...prev, ...map }));
        if (speakLatest && voiceEnabledRef.current) {
          const firstKey = Object.keys(map)[0];
          if (firstKey && firstKey !== lastSpokenBallIdRef.current) {
            lastSpokenBallIdRef.current = firstKey;
            voiceSpeakRef.current(map[firstKey].text);
          }
        }
      } catch {
        // Silent fallback so real feed always stays usable.
      } finally {
        setLoadingCommentary(false);
      }
    },
    [],
  );

  const loadDetail = useCallback(
    async (fixtureId) => {
      if (!fixtureId) return;
      setLoadingDetail(true);
      try {
        const resp = await fetchRealFixture(fixtureId);
        setDetail(resp);
        setRefreshTick((t) => t + 1);
        setError('');
        const latestBall = resp.balls?.[0];
        if (latestBall && String(latestBall.id) !== lastSpokenBallIdRef.current) {
          await loadCommentary(fixtureId, { speakLatest: true });
        }
      } catch (err) {
        setError(err.message);
      } finally {
        setLoadingDetail(false);
      }
    },
    [loadCommentary],
  );

  useEffect(() => {
    loadList();
    const id = window.setInterval(loadList, 25000);
    return () => window.clearInterval(id);
  }, [loadList]);

  useEffect(() => {
    if (!selectedId) return undefined;
    lastSpokenBallIdRef.current = null;
    setCommentary({});
    loadDetail(selectedId);
    loadCommentary(selectedId, { speakLatest: false });
    const id = window.setInterval(() => loadDetail(selectedId), 25000);
    return () => window.clearInterval(id);
  }, [selectedId, loadDetail, loadCommentary]);

  // Live WebSocket room for real match public chat
  useEffect(() => {
    if (!chatMatchId) return undefined;
    let active = true;
    let ws = null;
    seenChatIdsRef.current = new Set();
    setChatMessages([]);

    fetchChatHistory(chatMatchId, 50)
      .then((resp) => {
        if (!active) return;
        for (const m of resp.messages || []) {
          mergeChatMessage(m);
        }
      })
      .catch(() => {});

    ws = new WebSocket(buildWsUrl(chatMatchId));
    ws.onmessage = (event) => {
      if (!active) return;
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'chat') {
          mergeChatMessage(msg);
        }
      } catch {
        // Ignore malformed frame
      }
    };

    return () => {
      active = false;
      if (ws) ws.close();
    };
  }, [chatMatchId, mergeChatMessage]);

  const askReal = useCallback(
    (q) => askRealFixture(selectedId, q),
    [selectedId],
  );

  if (loadingList) {
    return (
      <div className="card kb-home-card bg-white p-4 text-center">
        <div className="spinner-border text-success mx-auto mb-2" role="status" />
        <div className="small text-secondary">Fetching live matches from Sportmonks...</div>
      </div>
    );
  }

  if (!configured) {
    return (
      <div className="card kb-home-card bg-white p-4">
        <h2 className="h5 fw-bold mb-2">Real Matches (Sportmonks)</h2>
        <p className="text-secondary small mb-0">
          Set <code>SPORTMONKS_API_TOKEN</code> in your <code>.env</code> to enable live
          real-world cricket scores here.
        </p>
      </div>
    );
  }

  const activeMatch = detail?.match || matches.find((m) => m.id === selectedId);
  const runsList = activeMatch?.runs || [];
  const latestRuns = runsList[runsList.length - 1];
  const scorecardList = detail?.scorecard || [];

  const tabs = [
    { id: 'feed', label: `Feed (${detail?.balls?.length || 0})` },
    { id: 'scorecard', label: 'Scorecard' },
    { id: 'predict', label: 'Predict' },
    { id: 'ask', label: 'Ask AI' },
    { id: 'chat', label: `Chat (${chatMessages.length})` },
  ];

  return (
    <div className="d-flex flex-column gap-3">
      {error && (
        <div className="alert alert-danger py-2 px-3 small mb-0" role="alert">
          {error}
        </div>
      )}

      {/* Match selector bar */}
      {matches.length === 0 ? (
        <div className="card kb-home-card bg-white p-4">
          <div className="small text-secondary">
            No real-world matches are live on Sportmonks right now. Switch to{' '}
            <strong>Live Demo (WS)</strong> for the 24/7 simulated match.
          </div>
        </div>
      ) : (
        <div className="d-flex flex-wrap gap-2 align-items-center justify-content-between">
          <div className="d-flex flex-wrap gap-2">
            {matches.map((m) => (
              <button
                key={m.id}
                type="button"
                className={`btn btn-sm ${
                  selectedId === m.id ? 'kb-btn-primary' : 'btn-outline-secondary bg-white'
                }`}
                onClick={() => setSelectedId(m.id)}
              >
                {m.title} ({m.status || 'LIVE'})
              </button>
            ))}
          </div>
          <button
            type="button"
            className="btn btn-outline-secondary btn-sm bg-white"
            onClick={() => {
              loadList();
              if (selectedId) loadDetail(selectedId);
            }}
          >
            Refresh
          </button>
        </div>
      )}

      {/* Real match Hero Scoreboard with AI Voice Commentary toggle */}
      {activeMatch && (
        <section className="kb-hero-score p-3 p-sm-4" aria-label="Real live scoreboard">
          <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-3">
            <div className="d-flex align-items-center gap-2 flex-wrap">
              <span className="kb-live-pill">
                <span className="kb-live-dot" aria-hidden="true" />
                {activeMatch.status || 'Live'}
              </span>
              <span className="badge text-bg-light text-dark">{activeMatch.title}</span>
              <span className="small opacity-75">Sportmonks Real Data &middot; 20s cache</span>
            </div>

            {voice.supported && (
              <div className="d-flex gap-2 align-items-center">
                <button
                  type="button"
                  className={`btn btn-sm fw-semibold ${
                    voice.enabled ? 'btn-warning text-dark' : 'btn-outline-light'
                  }`}
                  onClick={() => {
                    voice.toggle();
                    if (!voice.enabled && detail?.balls?.[0]) {
                      const first = detail.balls[0];
                      const line =
                        commentary[String(first.id)]?.text ||
                        `${first.bowler} to ${first.batter}, ${first.score_name}`;
                      voice.speak(line);
                    }
                  }}
                >
                  {voice.enabled ? 'Voice ON' : 'Voice OFF'}
                </button>
                {voice.speaking && (
                  <button
                    type="button"
                    className="btn btn-outline-light btn-sm"
                    onClick={voice.stop}
                  >
                    Stop
                  </button>
                )}
              </div>
            )}
          </div>

          <div className="row g-3 align-items-end">
            <div className="col-12 col-sm-7">
              {latestRuns ? (
                <>
                  <div className="small text-uppercase opacity-75 fw-semibold">
                    {latestRuns.team} batting &middot; Innings {latestRuns.inning}
                  </div>
                  <div className="display-5 fw-bold mb-1" aria-live="polite">
                    {latestRuns.score}/{latestRuns.wickets}
                    <span className="fs-5 fw-normal opacity-75 ms-2">
                      ({latestRuns.overs} ov)
                    </span>
                  </div>
                  <div className="d-flex flex-wrap gap-3 small opacity-90">
                    <span>
                      CRR: <strong>{Number(latestRuns.run_rate || 0).toFixed(2)}</strong>
                    </span>
                    {activeMatch.note && <span>{activeMatch.note}</span>}
                  </div>
                </>
              ) : (
                <div className="h4 fw-bold mb-0">{activeMatch.title}</div>
              )}
            </div>

            <div className="col-12 col-sm-5">
              {runsList.length > 0 && (
                <div className="kb-crease-box small">
                  {runsList.map((r) => (
                    <div
                      key={r.inning}
                      className="d-flex justify-content-between align-items-center"
                    >
                      <span className="fw-semibold">
                        {r.team} (Inn {r.inning})
                      </span>
                      <span>
                        {r.score}/{r.wickets} ({r.overs})
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </section>
      )}

      {/* Full tabbed panel: Feed + AI Voice, Scorecard, Predict, Ask AI, Chat */}
      {selectedId && (
        <div className="card kb-home-card bg-white p-3">
          <div
            className="nav nav-pills kb-section-tabs bg-light rounded-3 p-1 mb-3 flex-nowrap overflow-auto gap-1"
            role="tablist"
          >
            {tabs.map((t) => (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={activeTab === t.id}
                className={`nav-link flex-fill text-nowrap py-2 px-2 small ${
                  activeTab === t.id ? 'active' : ''
                }`}
                onClick={() => setActiveTab(t.id)}
              >
                {t.label}
              </button>
            ))}
          </div>

          {activeTab === 'feed' && (
            <div>
              <div className="d-flex justify-content-between align-items-center mb-2 gap-2">
                <span className="small text-secondary">
                  {loadingDetail
                    ? 'Updating real match...'
                    : loadingCommentary
                      ? 'Generating AI commentary...'
                      : 'Click Listen on any ball for AI voice commentary.'}
                </span>
                <button
                  type="button"
                  className="btn btn-outline-success btn-sm"
                  onClick={() => loadCommentary(selectedId, { speakLatest: true })}
                  disabled={loadingCommentary}
                >
                  Refresh AI lines
                </button>
              </div>

              {!detail ? (
                <div className="small text-secondary py-3 text-center">
                  Loading ball-by-ball details...
                </div>
              ) : (detail.balls || []).length === 0 ? (
                <div className="small text-secondary py-3 text-center">
                  No ball-by-ball data returned yet.
                </div>
              ) : (
                <div className="kb-feed-scroll">
                  {detail.balls.map((b) => {
                    const comm = commentary[String(b.id)];
                    const speakText =
                      comm?.text ||
                      `Over ${b.ball}. ${b.bowler} to ${b.batter}. ${b.score_name}.`;
                    return (
                      <div
                        key={b.id}
                        className="kb-ball-row py-2 d-flex align-items-start gap-2 gap-sm-3"
                      >
                        <div className="text-center pt-1 fw-bold small" style={{ minWidth: '38px' }}>
                          {b.ball}
                        </div>
                        <span className={`${realChipClass(b)} mt-1`}>{realChipLabel(b)}</span>
                        <div className="flex-grow-1 min-w-0">
                          <div className="small fw-semibold text-truncate">
                            {b.bowler} to {b.batter}
                          </div>
                          <div className="small text-secondary">
                            {b.score_name}
                            {b.team ? ` · ${b.team}` : ''}
                          </div>
                          {comm && (
                            <div className="small text-success mt-1 fst-italic">
                              {comm.text}
                            </div>
                          )}
                        </div>
                        {voice.supported && (
                          <button
                            type="button"
                            className="btn btn-outline-secondary btn-sm py-0 px-2 mt-1"
                            onClick={() => voice.speak(speakText)}
                            title="Play AI voice commentary"
                            aria-label="Play AI voice commentary"
                          >
                            Listen
                          </button>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {activeTab === 'scorecard' && (
            <div className="d-flex flex-column gap-4">
              {scorecardList.length === 0 ? (
                <div className="small text-secondary text-center py-3">
                  Scorecard will appear once balls are available.
                </div>
              ) : (
                scorecardList.map((inn) => (
                  <div key={inn.innings}>
                    <div className="d-flex justify-content-between align-items-center mb-2">
                      <h3 className="h6 fw-bold mb-0">
                        Innings {inn.innings}: {inn.team}
                      </h3>
                      <span className="badge text-bg-success">
                        {inn.runs}/{inn.wickets} ({inn.overs}) &middot; RR{' '}
                        {Number(inn.run_rate).toFixed(2)}
                      </span>
                    </div>

                    <div className="table-responsive mb-3">
                      <table className="table table-sm table-striped align-middle mb-0 small">
                        <thead>
                          <tr>
                            <th>Batter</th>
                            <th className="text-end">R</th>
                            <th className="text-end">B</th>
                            <th className="text-end">4s</th>
                            <th className="text-end">6s</th>
                            <th className="text-end">SR</th>
                          </tr>
                        </thead>
                        <tbody>
                          {inn.batters.map((bt) => (
                            <tr key={bt.name}>
                              <td className="fw-semibold">
                                {bt.name}
                                {!bt.out ? ' *' : ''}
                              </td>
                              <td className="text-end fw-semibold">{bt.runs}</td>
                              <td className="text-end">{bt.balls}</td>
                              <td className="text-end">{bt.fours}</td>
                              <td className="text-end">{bt.sixes}</td>
                              <td className="text-end">{Number(bt.strike_rate).toFixed(1)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>

                    <div className="table-responsive">
                      <table className="table table-sm table-striped align-middle mb-0 small">
                        <thead>
                          <tr>
                            <th>Bowler</th>
                            <th className="text-end">O</th>
                            <th className="text-end">R</th>
                            <th className="text-end">W</th>
                            <th className="text-end">Econ</th>
                          </tr>
                        </thead>
                        <tbody>
                          {inn.bowlers.map((bw) => (
                            <tr key={bw.name}>
                              <td className="fw-semibold">{bw.name}</td>
                              <td className="text-end">{bw.overs}</td>
                              <td className="text-end">{bw.runs}</td>
                              <td className="text-end fw-semibold">{bw.wickets}</td>
                              <td className="text-end">{Number(bw.economy).toFixed(2)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                ))
              )}
            </div>
          )}

          {activeTab === 'predict' && chatMatchId && (
            <PredictionsPanel
              matchId={chatMatchId}
              token={token}
              refreshKey={refreshTick}
              currentCycle={1}
            />
          )}

          {activeTab === 'ask' && <AskPanel matchId={chatMatchId} askFn={askReal} />}

          {activeTab === 'chat' && chatMatchId && (
            <ChatPanel
              matchId={chatMatchId}
              token={token}
              messages={chatMessages}
              user={user}
            />
          )}
        </div>
      )}
    </div>
  );
}
