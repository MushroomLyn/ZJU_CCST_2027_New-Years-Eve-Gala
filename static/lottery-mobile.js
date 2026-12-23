function setupLotteryMobile(form) {
  const storageKey = 'ny_lottery_participation';
  const art = document.querySelector('#lottery-join-art');
  const message = document.querySelector('#message-box');
  const drawing = document.querySelector('#lottery-drawing');
  const thanks = document.querySelector('#lottery-thanks');
  const award = document.querySelector('#claim-card');
  const prizeName = document.querySelector('#lottery-prize-name');
  const sendAgain = document.querySelector('#lottery-send-again');
  const backToPrize = document.querySelector('#lottery-back-to-prize');
  const receiptCard = claimCard(award);
  let participation = null;
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) || 'null');
    if (saved?.runId && saved?.participantId && saved?.token) participation = saved;
  } catch (_) {}
  let latest;
  let result;
  let displayedReceipt;
  let view = 'home';
  let requestedIdentity;
  let prefetched = false;
  let composing = false;

  function participantFor(value) {
    const runId = value.round_one_run_id;
    if (participation && (participation.runId === runId || history.state?.lotteryRun === participation.runId)) {
      return participation;
    }
    const saved = findSavedClaim('round1', runId);
    return saved ? { runId, participantId: saved.participantId, legacyToken: saved.token } : null;
  }

  function prefetchResults() {
    if (prefetched) return;
    prefetched = true;
    for (const image of ['drawing', 'thanks', 'toothbrush', 'dryer', 'speaker']) {
      const link = document.createElement('link');
      link.rel = 'prefetch';
      link.as = 'image';
      link.href = `/assets/lottery-mobile-${image}-v4.webp`;
      document.head.append(link);
    }
  }

  function setView(nextView) {
    if (sendAgain) sendAgain.hidden = true;
    if (backToPrize) backToPrize.hidden = true;
    if (view !== nextView) window.scrollTo(0, 0);
    view = nextView;
    const canSend = view === 'home' || view === 'sent';
    art.hidden = !canSend;
    art.classList.toggle('lottery-sent-art', view === 'sent');
    art.setAttribute('aria-label', view === 'sent' ? '发送成功，请等待开奖。欢迎继续发送弹幕祝福。' : '扫码送祝福');
    form.hidden = !canSend;
    message.hidden = !canSend;
    drawing.hidden = view !== 'drawing';
    thanks.hidden = view !== 'lost';
    if (view !== 'won') award.hidden = true;
  }

  function credentialsFor(participant) {
    if (!participant) return {};
    return participant.token ? { participation_token: participant.token } : { claim_token: participant.legacyToken };
  }

  function matchesResult(participant) {
    return Boolean(result && result.runId === participant.runId && result.participantId === participant.participantId);
  }

  async function fetchResult(participant) {
    const key = `${participant.runId}:${participant.participantId}`;
    if (requestedIdentity === key) return;
    requestedIdentity = key;
    let retry = false;
    try {
      const response = await fetch('/api/lottery/result', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(credentialsFor(participant)),
      });
      if (!response.ok && response.status !== 404) throw new Error('暂时无法获取开奖结果');
      const value = response.ok ? await response.json() : { status: 'closed' };
      const current = participantFor(latest);
      if (current?.runId !== participant.runId || current?.participantId !== participant.participantId) return;
      if (value.status === 'pending') {
        retry = true;
        return;
      }
      result = { ...value, runId: participant.runId, participantId: participant.participantId };
      update(latest);
    } catch (_) {
      retry = true;
    } finally {
      if (retry) {
        setTimeout(() => {
          if (requestedIdentity === key) requestedIdentity = null;
          if (latest) update(latest);
        }, 3500);
      } else if (requestedIdentity === key) {
        requestedIdentity = null;
      }
    }
  }

  function update(value) {
    latest = value;
    const participant = participantFor(value);
    if (!participant) {
      setView('home');
      return;
    }
    prefetchResults();
    const matchingResult = matchesResult(participant);
    if (matchingResult && result.status === 'won') {
      if (displayedReceipt !== result) {
        displayedReceipt = result;
        award.dataset.prize = result.prize_id || 'general';
        prizeName.textContent = `奖品：${result.prize}`;
        const saved = saveClaim('round1', result.runId, result.claim_token, result.name, result.participantId);
        receiptCard.show(saved);
      }
      const canSend = value.mode === 'lottery' && value.active_round === 1 && value.collecting && !value.rounds['1'].draw_complete;
      if (composing && canSend) {
        setView('sent');
        if (backToPrize) backToPrize.hidden = false;
      } else {
        composing = false;
        setView('won');
        award.hidden = false;
        if (sendAgain) sendAgain.hidden = !canSend;
      }
      return;
    }
    if (matchingResult && result.status === 'closed') {
      const wasShowingHome = view === 'home';
      setView('home');
      if (!wasShowingHome || !message.textContent) {
        message.textContent = '原场次的参与记录已结束或已重置。请扫描当前大屏二维码参加本场抽奖。';
      }
      return;
    }
    const currentRun = participant.runId === value.round_one_run_id;
    const round = value.rounds['1'];
    const announcedWinner = currentRun && value.winners.some((winner) => winner.round === 1
      && winner.run_id === participant.runId && winner.participant_id === participant.participantId);
    if ((matchingResult && result.status === 'lost')
      || (currentRun && round.draw_complete && round.drawn > 0 && !announcedWinner)) {
      setView('lost');
    } else if (announcedWinner || !currentRun || round.draw_complete) {
      setView('drawing');
      fetchResult(participant);
    } else {
      const collecting = value.mode === 'lottery' && value.active_round === 1 && value.collecting;
      setView(collecting ? 'sent' : 'drawing');
    }
  }

  sendAgain?.addEventListener('click', () => {
    composing = true;
    update(latest);
    form.dispatchEvent(new Event('lottery:compose'));
  });
  backToPrize?.addEventListener('click', () => {
    composing = false;
    update(latest);
  });

  return {
    update,
    credentials(runId) {
      if (participation?.runId === runId) {
        return matchesResult(participation) && result.status === 'closed' ? {} : credentialsFor(participation);
      }
      const saved = findSavedClaim('round1', runId);
      if (saved && matchesResult({ runId, participantId: saved.participantId }) && result.status === 'closed') return {};
      return saved ? { claim_token: saved.token } : {};
    },
    accept(response, value) {
      participation = { token: response.participation_token, runId: response.run_id, participantId: response.participant_id };
      try { localStorage.setItem(storageKey, JSON.stringify(participation)); } catch (_) {}
      history.replaceState({ ...history.state, lotteryRun: participation.runId }, '');
      update(value);
    },
    finished() {
      return view === 'won' || view === 'lost';
    },
  };
}
