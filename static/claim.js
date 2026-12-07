const CLAIM_STORAGE_KEY = 'ny_claim_receipts';

function savedClaims() {
  try {
    const value = JSON.parse(localStorage.getItem(CLAIM_STORAGE_KEY) || '[]');
    return Array.isArray(value) ? value : [];
  } catch (_) {
    return [];
  }
}

function findSavedClaim(scope, runId) {
  return savedClaims().find((item) => item.scope === scope && item.runId === runId) || null;
}

function latestSavedClaim(scope) {
  return savedClaims().find((item) => item.scope === scope) || null;
}

function saveClaim(scope, runId, token, nickname, participantId) {
  const receipt = { scope, runId, token, nickname, participantId, savedAt: Date.now() };
  const records = savedClaims().filter((item) => item.scope !== scope || item.runId !== runId);
  records.unshift(receipt);
  try {
    localStorage.setItem(CLAIM_STORAGE_KEY, JSON.stringify(records.slice(0, 30)));
  } catch (_) {
    // The visible receipt can still be copied or downloaded when storage is unavailable.
  }
  return receipt;
}

function claimCard(element) {
  let receipt = null;
  const code = element.querySelector('[data-claim-code]');
  const feedback = element.querySelector('[data-claim-feedback]');
  const status = element.querySelector('[data-claim-status]');

  element.querySelector('[data-copy-claim]').addEventListener('click', async () => {
    if (!receipt) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(receipt.token);
      } else {
        const field = document.createElement('textarea');
        field.value = receipt.token;
        field.style.position = 'fixed';
        field.style.opacity = '0';
        document.body.append(field);
        field.select();
        const copied = document.execCommand('copy');
        field.remove();
        if (!copied) throw new Error('copy unavailable');
      }
      feedback.textContent = '令牌已复制。';
    } catch (_) {
      feedback.textContent = '复制失败，请长按令牌复制，或下载保存。';
    }
  });

  element.querySelector('[data-save-claim]').addEventListener('click', () => {
    if (!receipt) return;
    const content = `2027 新年晚会领奖令牌\n昵称：${receipt.nickname}\n令牌：${receipt.token}\n\n领奖时请出示此令牌。\n`;
    const url = URL.createObjectURL(new Blob([content], { type: 'text/plain;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `新年晚会领奖令牌-${receipt.scope}.txt`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    feedback.textContent = '令牌文件已开始下载。';
  });

  return {
    show(value) {
      receipt = value;
      element.hidden = !value;
      if (value) {
        code.textContent = value.token;
        feedback.textContent = '';
      }
    },
    status(value) {
      status.textContent = value;
    },
  };
}
