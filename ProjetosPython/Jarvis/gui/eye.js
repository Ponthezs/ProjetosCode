// J.A.R.V.I.S - "Olho" de partículas reativo à voz
//
// Substitui o orbe antigo por um olho feito de milhares de partículas que
// fluem do centro para fora (como fibras de uma íris). Cor, energia, tamanho
// da pupila e rotação mudam conforme o estado do assistente:
//   idle       -> roxo/rosa, respiração lenta
//   listening  -> ciano, pulsando de leve
//   processing -> âmbar, girando rápido
//   speaking   -> laranja/vermelho "fogo", pulsando como se fosse a voz
//
// API global:
//   window.jarvisEye.setState('idle' | 'listening' | 'processing' | 'speaking')
//   window.jarvisEye.setLevel(0..1)   // nível de áudio real (opcional); se
//                                     // nunca for chamado, a fala é simulada.

(function () {
    const canvas = document.getElementById('jarvis-eye');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');

    // Paletas por estado: inner = cor perto da pupila, outer = borda da íris
    const STATES = {
        idle:       { inner: [255, 120, 220], outer: [120, 60, 200],  glow: [170, 70, 255], energy: 0.25, pupil: 0.30, spin: 0.03, flow: 0.25 },
        listening:  { inner: [140, 255, 255], outer: [0, 120, 255],   glow: [0, 200, 255],  energy: 0.45, pupil: 0.24, spin: 0.06, flow: 0.45 },
        processing: { inner: [255, 230, 140], outer: [255, 140, 20],  glow: [255, 170, 40], energy: 0.55, pupil: 0.20, spin: 0.60, flow: 0.60 },
        speaking:   { inner: [255, 240, 170], outer: [230, 40, 10],   glow: [255, 80, 20],  energy: 1.00, pupil: 0.17, spin: 0.10, flow: 1.00 },
    };

    const cur = JSON.parse(JSON.stringify(STATES.idle));
    let target = STATES.idle;
    let stateName = 'idle';

    let externalLevel = null;      // nível vindo de fora (áudio real)
    let externalLevelAt = 0;
    let simLevel = 0, simTarget = 0, simNext = 0;
    let level = 0;                 // nível suavizado usado no desenho

    let W = 0, H = 0, DPR = 1, R = 0, cx = 0, cy = 0;
    let particles = [];

    // O olho acompanha o mouse de leve (parallax)
    let baseX = 0, baseY = 0, offX = 0, offY = 0, wantX = 0, wantY = 0;
    window.addEventListener('mousemove', (e) => {
        const rect = canvas.getBoundingClientRect();
        const mx = (e.clientX - rect.left) * DPR, my = (e.clientY - rect.top) * DPR;
        wantX = Math.max(-1, Math.min(1, (mx - baseX) / (W / 2))) * R * 0.12;
        wantY = Math.max(-1, Math.min(1, (my - baseY) / (H / 2))) * R * 0.12;
    });
    window.addEventListener('mouseleave', () => { wantX = 0; wantY = 0; });

    // Publica a cor atual como variável CSS (--accent) pra o HUD acompanhar
    let accentTick = 0;
    function publishAccent() {
        if (++accentTick % 4) return;
        const c = cur.glow;
        document.documentElement.style.setProperty('--accent', `${c[0] | 0}, ${c[1] | 0}, ${c[2] | 0}`);
    }

    function makeParticle() {
        const flare = Math.random() < 0.12;
        return {
            a: Math.random() * Math.PI * 2,
            r: Math.random(),
            v: 0.002 + Math.random() * 0.006,
            jitter: (Math.random() - 0.5) * 0.04,
            phase: Math.random() * Math.PI * 2,
            size: 0.6 + Math.random() * 1.6,
            flare,
            reach: flare ? 1.15 + Math.random() * 0.45 : 0.85 + Math.random() * 0.2,
        };
    }

    function resize() {
        const rect = canvas.getBoundingClientRect();
        DPR = Math.min(window.devicePixelRatio || 1, 2);
        W = Math.max(1, Math.floor(rect.width * DPR));
        H = Math.max(1, Math.floor(rect.height * DPR));
        canvas.width = W;
        canvas.height = H;
        baseX = W / 2;
        baseY = H * 0.47;
        cx = baseX + offX;
        cy = baseY + offY;
        R = Math.min(W, H) * 0.24;
        const count = Math.round(Math.min(3200, Math.max(1200, (W * H) / 120)));
        particles = Array.from({ length: count }, makeParticle);
    }

    const lerp = (a, b, t) => a + (b - a) * t;
    const lerp3 = (a, b, t) => [lerp(a[0], b[0], t), lerp(a[1], b[1], t), lerp(a[2], b[2], t)];
    const rgba = (c, a) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;

    function updateParams(dt) {
        const k = 1 - Math.pow(0.02, dt);  // transição suave entre estados (~1s)
        cur.inner = lerp3(cur.inner, target.inner, k);
        cur.outer = lerp3(cur.outer, target.outer, k);
        cur.glow = lerp3(cur.glow, target.glow, k);
        for (const key of ['energy', 'pupil', 'spin', 'flow']) cur[key] = lerp(cur[key], target[key], k);
    }

    function updateLevel(now, dt) {
        let want;
        if (externalLevel !== null && now - externalLevelAt < 400) {
            want = externalLevel;
        } else if (stateName === 'speaking') {
            // Simula "sílabas": alvos aleatórios a cada 70-180ms
            if (now > simNext) {
                simTarget = Math.random() < 0.15 ? 0.1 : 0.35 + Math.random() * 0.65;
                simNext = now + 70 + Math.random() * 110;
            }
            simLevel = lerp(simLevel, simTarget, 1 - Math.pow(0.0005, dt));
            want = simLevel;
        } else if (stateName === 'listening') {
            want = 0.15 + 0.1 * Math.sin(now / 450);
        } else {
            want = 0.08 + 0.05 * Math.sin(now / 900);
        }
        level = lerp(level, want, 1 - Math.pow(0.001, dt));
    }

    let last = performance.now();
    let rot = 0;

    function frame(now) {
        const dt = Math.min(0.05, (now - last) / 1000);
        last = now;
        updateParams(dt);
        updateLevel(now, dt);
        rot += cur.spin * dt;
        publishAccent();
        const ease = 1 - Math.pow(0.05, dt);
        offX = lerp(offX, wantX, ease);
        offY = lerp(offY, wantY, ease);
        cx = baseX + offX;
        cy = baseY + offY;

        // Rastro: apaga parcialmente o quadro anterior mantendo o fundo transparente
        ctx.globalCompositeOperation = 'destination-out';
        ctx.fillStyle = 'rgba(0,0,0,0.28)';
        ctx.fillRect(0, 0, W, H);

        const pulse = 1 + level * 0.18 * cur.energy;
        const irisR = R * pulse;
        const pupilR = R * cur.pupil * (1 - level * 0.25);

        // Halo de fundo
        ctx.globalCompositeOperation = 'lighter';
        const halo = ctx.createRadialGradient(cx, cy, pupilR, cx, cy, irisR * 2.1);
        halo.addColorStop(0, rgba(cur.glow, 0.10 + 0.12 * level));
        halo.addColorStop(0.5, rgba(cur.glow, 0.04 + 0.05 * level));
        halo.addColorStop(1, rgba(cur.glow, 0));
        ctx.fillStyle = halo;
        ctx.fillRect(0, 0, W, H);

        // Partículas (fibras da íris)
        const flow = cur.flow * (0.6 + level * 1.4);
        const t = now / 1000;
        for (const p of particles) {
            p.r += p.v * flow * dt * 60;
            if (p.r > 1) { p.r = 0; p.a = Math.random() * Math.PI * 2; }

            const wobble = Math.sin(t * 2 + p.phase + p.a * 6) * 0.05 * (0.4 + level);
            const reach = p.flare ? 1 + (p.reach - 1) * (0.3 + level * cur.energy) : p.reach;
            const dist = pupilR + (irisR * reach - pupilR) * p.r * (1 + wobble);
            const ang = p.a + rot + p.jitter * p.r;

            const ca = Math.cos(ang), sa = Math.sin(ang);
            const x = cx + ca * dist;
            const y = cy + sa * dist;

            // Mais brilhante perto da pupila, some nas pontas
            const fadeIn = Math.min(1, p.r * 8);
            const fadeOut = 1 - p.r;
            const alpha = fadeIn * fadeOut * (0.35 + 0.65 * cur.energy * (0.5 + level));
            if (alpha <= 0.01) continue;

            const col = lerp3(cur.inner, cur.outer, Math.pow(p.r, 0.7));
            // Fibra radial curta (mais longa quanto mais energia/voz)
            const len = R * (0.03 + 0.09 * p.r) * (0.6 + level * cur.energy * 1.2);
            ctx.strokeStyle = rgba(col, Math.min(1, alpha));
            ctx.lineWidth = p.size * DPR * (0.6 + level * 0.5);
            ctx.beginPath();
            ctx.moveTo(x, y);
            ctx.lineTo(x + ca * len, y + sa * len);
            ctx.stroke();
        }

        // Anel brilhante na borda da pupila
        ctx.globalCompositeOperation = 'lighter';
        const ring = ctx.createRadialGradient(cx, cy, pupilR * 0.85, cx, cy, pupilR * 1.9);
        ring.addColorStop(0, rgba(cur.inner, 0));
        ring.addColorStop(0.25, rgba(cur.inner, 0.35 + 0.4 * level));
        ring.addColorStop(1, rgba(cur.inner, 0));
        ctx.fillStyle = ring;
        ctx.beginPath();
        ctx.arc(cx, cy, pupilR * 1.9, 0, Math.PI * 2);
        ctx.fill();

        // Pupila escura
        ctx.globalCompositeOperation = 'source-over';
        const pupil = ctx.createRadialGradient(cx, cy, 0, cx, cy, pupilR);
        pupil.addColorStop(0, 'rgba(0,0,0,0.95)');
        pupil.addColorStop(0.8, 'rgba(5,0,10,0.85)');
        pupil.addColorStop(1, 'rgba(0,0,0,0)');
        ctx.fillStyle = pupil;
        ctx.beginPath();
        ctx.arc(cx, cy, pupilR, 0, Math.PI * 2);
        ctx.fill();

        requestAnimationFrame(frame);
    }

    window.jarvisEye = {
        setState(name) {
            if (!STATES[name]) name = 'idle';
            stateName = name;
            target = STATES[name];
        },
        setLevel(v) {
            externalLevel = Math.max(0, Math.min(1, Number(v) || 0));
            externalLevelAt = performance.now();
        },
    };

    if ('ResizeObserver' in window) new ResizeObserver(resize).observe(canvas);
    window.addEventListener('resize', resize);
    resize();
    requestAnimationFrame(frame);
})();
