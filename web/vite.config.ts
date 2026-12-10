import { randomBytes } from 'node:crypto';
import type { IncomingMessage, ServerResponse } from 'node:http';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { AccessToken, AgentDispatchClient } from 'livekit-server-sdk';
import { defineConfig, loadEnv, type Plugin } from 'vite';

// YAM_AGENT_NAME, as the agent's: a second worker under another name can't take this page's jobs.
const AGENT_NAME = process.env.YAM_AGENT_NAME || 'yam-agent';

/** GET /api/token: a viewer token for the robot's room, and an agent
 * dispatched into it for this tab. The key and secret stay on this server:
 * they come from the project's .env / .env.local, as the Python peers' do. */
function tokenServer(): Plugin {
  const env = { ...loadEnv('', '..', ''), ...process.env } as Record<string, string>;
  const handle = async (_req: IncomingMessage, res: ServerResponse) => {
    try {
      const { LIVEKIT_URL: url, LIVEKIT_API_KEY: key, LIVEKIT_API_SECRET: secret, LIVEKIT_ROOM: room } = env;
      if (!url || !key || !secret || !room) throw new Error('set LIVEKIT_URL, _API_KEY, _API_SECRET and _ROOM in .env');
      const identity = `web-${randomBytes(3).toString('hex')}`;
      const at = new AccessToken(key, secret, { identity, name: 'web', ttl: '6h' });
      at.addGrant({ room, roomJoin: true, canSubscribe: true, canPublish: false, canPublishData: true });
      await new AgentDispatchClient(url.replace(/^ws/, 'http'), key, secret).createDispatch(room, AGENT_NAME, {
        metadata: JSON.stringify({ identity }),
      });
      res.setHeader('content-type', 'application/json');
      res.end(JSON.stringify({ url, token: await at.toJwt(), identity, room }));
    } catch (e) {
      res.statusCode = 500;
      res.end(JSON.stringify({ error: String(e instanceof Error ? e.message : e) }));
    }
  };
  return {
    name: 'token-server',
    configureServer: (server) => void server.middlewares.use('/api/token', handle),
    configurePreviewServer: (server) => void server.middlewares.use('/api/token', handle),
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), tokenServer()],
  define: { __AGENT_NAME__: JSON.stringify(AGENT_NAME) },
  server: { port: 5173 },
});
