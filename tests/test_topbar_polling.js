const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const source = fs.readFileSync(path.join(__dirname, '../app/static/app.js'), 'utf8');
const start = source.indexOf('function topbarStatusFromSnapshot(snapshot) {');
const end = source.indexOf('function renderTopbarStatus(snapshot)', start);
assert(start >= 0 && end > start);
for (const [ready, polling, expected] of [
    [true, false, 'Telegram API отвечает'],
    [true, true, 'Telegram-бот работает'],
    [true, undefined, 'Telegram API отвечает'],
    [false, false, 'Telegram API отвечает'],
]) {
    const context = vm.createContext({ENABLE_KEY_POOL: false, ENABLE_TELEGRAM: true, botReady: ready,
        webStatusIsPending: () => false, apiStatusRequiresAttention: () => false});
    vm.runInContext(source.slice(start, end), context);
    context.snapshot = {bot_polling: polling, web: {api_status: '✅ Доступ к api.telegram.org подтверждён'}};
    assert.strictEqual(vm.runInContext('topbarStatusFromSnapshot(snapshot)[1]', context), expected);
}
console.log('Topbar separates process readiness from Telegram polling: 4 passed');
