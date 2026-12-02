// Lists the showcase clips present in out/footage/showcase/ for src/showcase/Showcase.tsx.
import fs from 'node:fs';
import path from 'node:path';
const root = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');
const dir = path.join(root, 'out', 'footage', 'showcase');
const clips = fs.existsSync(dir) ? fs.readdirSync(dir).filter((f) => f.endsWith('.mp4')).map((f) => `showcase/${f}`) : [];
fs.writeFileSync(path.join(root, 'src', 'showcase', 'footage.gen.json'), JSON.stringify(clips, null, 1) + '\n');
console.log(`[showcase] ${clips.length} clip(s)`);
