import http from 'node:http';
import { RelationalDataStore } from './data/DataStore.ts';
import { PlatformService } from './services/PlatformService.ts';
import { createApiHandler } from './router.ts';

const PORT = Number(process.env.PORT || 4000);

const store = new RelationalDataStore();
store.loadAll();

const service = new PlatformService(store);
const handler = createApiHandler(service, store);

const server = http.createServer(handler);

server.listen(PORT, () => {
  const health = service.getHealth();
  console.log(
    `[Supply Chain Backend API] Listening on http://localhost:${PORT} | ${health.tablesLoaded} CSV tables loaded (${health.totalRows.toLocaleString()} rows) in ${health.loadDurationMs}ms`
  );
});
