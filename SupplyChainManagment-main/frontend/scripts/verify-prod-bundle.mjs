import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const DIST_ASSETS = path.resolve(__dirname, '../dist/assets');

const FORBIDDEN_PATTERNS = [
  'DEV PERSONA SIMULATOR',
  'DEV_PLATFORM_PERSONAS',
  'PLATFORM_PERSONAS',
  'Sarah Chen',
  'Marcus Vance',
  'Alex Rivera',
  'Elena Rostova',
  'sarah.chen@platform.internal',
  'marcus.vance@platform.internal',
];

if (!fs.existsSync(DIST_ASSETS)) {
  console.error(`[ERROR] dist/assets directory not found at: ${DIST_ASSETS}. Run build first.`);
  process.exit(1);
}

const files = fs.readdirSync(DIST_ASSETS);
let totalFilesScanned = 0;
let leaksFound = 0;

console.log(`\n==================================================`);
console.log(`🔍 SCANNING PRODUCTION BUNDLE FOR DEV LEAKAGE`);
console.log(`Directory: ${DIST_ASSETS}`);
console.log(`Patterns: ${FORBIDDEN_PATTERNS.join(', ')}`);
console.log(`==================================================\n`);

for (const file of files) {
  const filePath = path.join(DIST_ASSETS, file);
  const stat = fs.statSync(filePath);
  if (!stat.isFile()) continue;

  totalFilesScanned++;
  const content = fs.readFileSync(filePath, 'utf-8');

  for (const pattern of FORBIDDEN_PATTERNS) {
    if (content.includes(pattern)) {
      console.error(`❌ LEAK DETECTED in ${file}: pattern "${pattern}" found!`);
      leaksFound++;
    }
  }
}

if (leaksFound > 0) {
  console.error(`\n🚨 FAILED: Found ${leaksFound} leak(s) in production assets.`);
  process.exit(1);
} else {
  console.log(`✅ SUCCESS: ${totalFilesScanned} files scanned. Zero dev persona or simulation leakage detected in production assets.`);
  process.exit(0);
}
