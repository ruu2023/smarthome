// 初回起動時に config.json を作る。ペアリングコードはサーバー上のボリュームにだけ保存する。
import { spawn } from 'node:child_process';
import { randomBytes, randomInt } from 'node:crypto';
import { existsSync, writeFileSync } from 'node:fs';

const dir = process.env.HOMEBRIDGE_DATA ?? '/data';
const file = `${dir}/config.json`;
if (!existsSync(file)) {
  const digits = String(randomInt(10_000_000, 98_765_432));
  const bytes = randomBytes(6);
  bytes[0] = (bytes[0] | 0x02) & 0xfe; // ローカル管理のユニキャスト MAC アドレス
  const bind = process.env.HOMEBRIDGE_BIND;
  writeFileSync(file, JSON.stringify({
    bridge: {
      name: 'Smarthome Bridge',
      username: bytes.toString('hex').toUpperCase().match(/../g).join(':'),
      port: Number(process.env.HOMEBRIDGE_PORT ?? 51826),
      pin: `${digits.slice(0, 3)}-${digits.slice(3, 5)}-${digits.slice(5)}`,
      ...(bind ? { bind: [bind] } : {}),
    },
    platforms: [{ platform: 'SmartHomeApi', name: 'SmartHomeApi', baseUrl: process.env.SMARTHOME_API_URL ?? 'http://127.0.0.1:4567' }],
  }, null, 2), { mode: 0o600 });
}
const child = spawn('./node_modules/.bin/homebridge',
  ['-U', dir, '-P', `${import.meta.dirname}/plugins`, '--strict-plugin-resolution', ...process.argv.slice(2)], { stdio: 'inherit' });
for (const signal of ['SIGTERM', 'SIGINT']) process.on(signal, () => child.kill(signal));
child.on('exit', (code) => process.exit(code ?? 1));
