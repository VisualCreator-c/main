using UnityEngine;

// All clips are local. Long-running layers share a continuous timeline across
// gear changes, so going onto ice or entering a cave never restarts a loop.
public sealed class AlpineAudio : MonoBehaviour
{
    AudioSource wind, rush, runners, edges, grit, stove, motor, musicTrack;
    AudioSource actor, feet, body, equipment, interfaceSounds;
    AudioSource powder, idle, track, ignition, gearbox, straps, swish;
    AudioEchoFilter actorEcho, bodyEcho;
    AudioClip[] steps, grunts, screams, cues;
    AudioClip strike, pole, hurt;
    AudioClip start, shutoff, shift, rattle, touchdown, spray;
    float masterGain = .65f;
    float previousImpact, previousLanding, voiceWait, strikeWait;
    float stride, polePhase, flightFade, motorRevs, room;
    int footIndex, gruntIndex, yellIndex, transmission=1, lastGear, crashSerial, previousCrash;
    bool poleActive, hasYelled, wasInFlight, scared, engineOn, falling;
    float rpm, damage, edge, brake, shiftTime, startTime, previousSlip, nextRattle, nextSpray;
    readonly System.Random variation = new System.Random(179);

    static AudioClip Clip(string name)
    {
        AudioClip clip = Resources.Load<AudioClip>("snd" + name);
        if (!clip) Debug.LogWarning("Missing audio resource snd" + name);
        return clip;
    }

    AudioSource Source(string name, bool looping = false)
    {
        var node = new GameObject(name);
        node.transform.SetParent(transform, false);
        var source = node.AddComponent<AudioSource>();
        source.playOnAwake = false;
        source.spatialBlend = 0;
        source.loop = looping;
        source.volume = 0;
        source.dopplerLevel = 0;
        if (looping)
        {
            source.clip = Clip(name);
            if (source.clip) source.Play();
        }
        return source;
    }

    static AudioEchoFilter Echo(AudioSource source, float delay)
    {
        var echo = source.gameObject.AddComponent<AudioEchoFilter>();
        echo.delay = delay;
        echo.decayRatio = .325f;
        echo.dryMix = 1;
        echo.wetMix = 0;
        return echo;
    }

    void Awake()
    {
        wind = Source("Wind", true);
        rush = Source("Rush", true);
        runners = Source("Glide", true);
        edges = Source("Edge", true);
        grit = Source("Granular", true);
        stove = Source("Stove", true);
        motor = Source("Motor", true);
        idle = Source("Idle", true);
        track = Source("Track", true);
        powder = Source("Powder", true);
        ignition = Source("Starter");
        gearbox = Source("Transmission");
        straps = Source("Hardware");
        swish = Source("Turn spray");
        start = Clip("Ignition");
        shutoff = Clip("EngineOff");
        shift = Clip("Shift");
        rattle = Clip("Rattle");
        touchdown = Clip("Touchdown");
        spray = Clip("Swish");
        musicTrack = Source("Summit", true);
        actor = Source("Voice");
        actorEcho = Echo(actor, 124);
        feet = Source("Boots");
        body = Source("Contact");
        bodyEcho = Echo(body, 86);
        equipment = Source("Equipment");
        interfaceSounds = Source("UI");
        steps = new[] {Clip("Step1"), Clip("Step2"), Clip("Step3"), Clip("Step4")};
        grunts = new[] {Clip("GruntA"), Clip("GruntB"), Clip("GruntC")};
        screams = new[] {Clip("YellA"), Clip("YellB")};
        hurt = Clip("Hurt");
        strike = Clip("Impact");
        pole = Clip("Pole");
        cues = new[] {Clip("Click"), Clip("Clip"), Clip("Tea"), Clip("Latch"), Clip("Turn"), Clip("Turn")};
    }

    // Sample the physics frame once. Cue() and Mix() retain their original
    // signatures so the title screen can mix music before the first run.
    public void Prepare(Movement p)
    {
        scared = p.scared && p.gear != Movement.Sled;
        falling = p.fallen > 0;
        rpm = Mathf.Clamp01(p.rpm);
        transmission = Mathf.Clamp(p.transmission, 1, 5);
        crashSerial = p.crashSerial;
        damage = Mathf.Clamp01(p.gearDamage);
        edge = Mathf.Clamp(p.edge,-1,1);
        brake = Mathf.Clamp01(p.brake);
    }

    static void Layer(AudioSource source, float volume, float pitch, float smoothing)
    {
        source.volume = Mathf.Lerp(source.volume, volume, smoothing);
        source.pitch = Mathf.Lerp(source.pitch, pitch, smoothing);
    }

    void Play(AudioSource source, AudioClip clip, float gain, float pitch = 1f, float pan = 0f)
    {
        if (!clip) return;
        source.volume = masterGain;
        source.panStereo = pan;
        source.pitch = pitch;
        source.PlayOneShot(clip, gain);
    }

    float Variation(float span)
    {
        return 1f + ((float)variation.NextDouble() * 2f - 1f) * span;
    }

    public void Cue(int id)
    {
        if (cues == null || id < 0 || id >= cues.Length) return;
        if (id == 0) Play(interfaceSounds, cues[id], .23f);
        else if (id == 4) Play(equipment, cues[id], .27f, 1.27f * Variation(.046f));
        else if (id == 5) Play(equipment, cues[id], .23f, .86f * Variation(.046f));
        else Play(equipment, cues[id], .38f, Variation(.041f));
    }

    void Footfalls(float dt, int gear, int mat, float speed, bool pushing, bool airborne)
    {
        if (gear == 0 && !airborne && !falling && speed > .32f)
        {
            stride += dt * Mathf.Min(3.88f, .55f + speed * .77f);
            if (stride >= 1)
            {
                stride -= 1;
                float gain = Mathf.Lerp(.25f, .375f, Mathf.Clamp01(speed / 5));
                float pitch = mat == 1 ? .86f : mat == 3 ? 1.16f : 1f;
                Play(feet, steps[footIndex & 3], gain, pitch * Variation(.09f), (footIndex & 1) == 0 ? -.16f : .16f);
                footIndex++;
            }
        }
        else stride = .67f;

        // Match Rider's pole plant at 170 ms during the 960 ms stroke.
        if (gear != 1 || !pushing || airborne || falling || brake > .2f)
        {
            poleActive = false;
            return;
        }
        if (!poleActive)
        {
            polePhase = .17f;
            poleActive = true;
        }
        polePhase -= dt;
        if (polePhase > 0) return;
        polePhase += .96f;
        Play(equipment, pole, mat == 3 ? .31f : .26f, (mat==3 ? 1.23f : 1f)*Variation(.053f));
        Play(feet, steps[footIndex++ & 3], .13f, 1.32f);
    }

    void Reactions(float dt, float airTime, float impact, float land, int gear)
    {
        voiceWait -= dt;
        strikeWait -= dt;
        bool airborne = airTime > .05f;
        bool voiced = gear != Movement.Sled;
        bool crashed = crashSerial > previousCrash;
        if (voiced && scared && airborne && !falling && !hasYelled && voiceWait <= 0)
        {
            Play(actor, screams[yellIndex++ & 1], .45f, .965f * Variation(.048f));
            hasYelled = true;
            voiceWait = 1.5f;
        }
        if (wasInFlight && (!airborne || falling))
        {
            // Fade the scream at touchdown, giving the impact a clear attack.
            if (hasYelled)
            {
                flightFade = .11f;
                voiceWait = .36f;
            }
            hasYelled = false;
        }
        wasInFlight = airborne;
        if (flightFade > 0)
        {
            flightFade -= dt;
            actor.volume = masterGain * Mathf.Clamp01(flightFade / .11f);
            if (flightFade <= 0) actor.Stop();
        }
        if (crashed || strikeWait <= 0 && impact > previousImpact + .045f)
        {
            Play(body, strike, .20f + .29f * impact, (voiced ? 1.03f : .76f) * Variation(.083f),edge*.13f);
            strikeWait = .28f;
            if (crashed)
            {
                Play(straps, rattle, .19f + .18f*damage, (voiced ? 1.05f : .77f)*Variation(.064f));
                nextRattle = 1.1f;
            }
            if (voiced && voiceWait <= 0 && (crashed || impact>.3f))
            {
                // Reserve the spoken reaction for hard contacts. Never put
                // a second cry on top of the one fading out on touchdown.
                AudioClip utterance = impact > .81f ? hurt : grunts[gruntIndex++ % grunts.Length];
                Play(actor, utterance, .26f + .14f * impact, Variation(.059f));
                voiceWait = .95f;
            }
        }
        else if (strikeWait <= 0 && land > previousLanding + .08f)
        {
            Play(body, touchdown, .12f + land * .27f, (gear == 3 ? .68f : gear == 2 ? .91f : 1.09f)*Variation(.06f));
            if (gear==3) Play(straps,rattle,.14f+.19f*land,.72f);
            else Play(feet, steps[footIndex++ & 3], .095f + .16f * land, .77f * Variation(.049f));
            strikeWait = .22f;
        }
    }

    void Drivetrain(float dt, bool sled, bool paused, bool push, float gain, float ground, float speed)
    {
        if (!paused && sled != engineOn)
        {
            engineOn = sled;
            ignition.Stop();
            gearbox.Stop();
            Play(ignition, sled ? start : shutoff, sled ? .49f : .33f, Variation(.025f));
            startTime = sled ? 1.1f : 0f;
            lastGear = transmission;
            motorRevs = shiftTime = 0;
        }
        bool engaged = sled && !paused && engineOn;
        if (engaged)
        {
            startTime = Mathf.Max(0,startTime-dt);
            shiftTime = Mathf.Max(0,shiftTime-dt);
            if (transmission != lastGear)
            {
                if (startTime < .37f && shiftTime < .085f)
                {
                    Play(gearbox,shift,.24f+.065f*rpm,transmission>lastGear ? 1.06f : .85f);
                    shiftTime=.16f;
                }
                lastGear=transmission;
            }
        }
        float dip = Mathf.Sin(shiftTime*19.635f);
        float response = 1f-Mathf.Exp(-dt*(shiftTime>0 ? 25 : 11));
        motorRevs = Mathf.Lerp(motorRevs,rpm*(1-.15f*dip),response);
        float crank = 28f + 104f*motorRevs;
        float high = Mathf.SmoothStep(0f,1f,Mathf.InverseLerp(30,57,crank));
        float clutch = engaged ? Mathf.SmoothStep(0,1,Mathf.InverseLerp(.58f,.08f,startTime)) : 0;
        float running = gain*clutch*(1-.38f*dip);
        float blend = 1f-Mathf.Exp(-dt*17);
        Layer(idle,running*Mathf.Sqrt(1-high)*.314f,Mathf.Min(2.2f,crank/28),blend);
        Layer(motor,running*Mathf.Sqrt(high)*(.282f+.095f*motorRevs+(push?.052f:0)),crank/64,blend);
        Layer(track,ground*clutch*(.213f+.065f*damage),.51f+Mathf.Min(1.37f,speed*.038f),blend);
    }

    void SurfaceTransients(float dt, int gear, int mat, float speed, float slip, bool flying)
    {
        nextRattle -= dt;
        nextSpray -= dt;
        if (flying || speed<2f || gear==Movement.Walk || falling) return;
        if (nextSpray<=0 && gear!=Movement.Sled && slip>.35f && previousSlip<=.35f)
        {
            Play(swish,spray,.15f+.13f*Mathf.Clamp01(speed/20f),
                 (mat==1 ? .84f : mat==3 ? 1.19f : 1f)*Variation(.077f),-.38f*edge);
            nextSpray=.48f;
        }
        if (nextRattle<=0 && damage>.2f && speed>5)
        {
            Play(straps,rattle,.035f+.133f*damage, (gear==Movement.Sled?.74f:1.04f)*Variation(.086f));
            nextRattle=(2.88f-1.72f*damage)*Variation(.34f);
        }
    }

    public void Mix(float dt, int gear, int mat, float speed, float slip, bool push,
                    float airTime, float impact, float land, float cave, float camp,
                    bool tent, bool paused, float master, float ambience, float music)
    {
        if (!wind) return;
        dt = Mathf.Clamp(dt, .001f, .16f);
        masterGain = Mathf.Clamp01(master);
        bool silent = gear==Movement.Sled || paused || tent;
        actor.mute = silent;
        if (silent)
        {
            if (actor.isPlaying) actor.Stop();
            voiceWait = flightFade = 0;
            wasInFlight = hasYelled = false;
        }
        float fast = 1f - Mathf.Exp(-14f * dt);
        float slow = 1f - Mathf.Exp(-4f * dt);
        float gameGain = paused ? 0f : masterGain;
        float outdoor = tent ? .09f : (1f - .86f * cave) * (1f - .37f * camp);
        float airSpeed = Mathf.Clamp01(speed / 34f);
        float speedGain = Mathf.Clamp01(speed / 16f);
        float musicGain = masterGain * music * (paused ? .21f : .31f);
        musicGain *= (1f - .35f * cave) * (voiceWait > 0 ? .64f : 1f);
        Layer(musicTrack, musicGain, 1f, slow);
        Layer(wind, gameGain * ambience * outdoor * (.23f + .25f * airSpeed), .90f + airSpeed * .29f, slow);
        Layer(rush, gameGain * ambience * outdoor * airSpeed * .41f, .69f + .76f * airSpeed, fast);
        Layer(stove, gameGain * ambience * (tent ? .32f : camp * .16f), 1f, slow);
        room = Mathf.Lerp(room, cave, slow);
        actorEcho.wetMix = silent ? 0f : room * .27f;
        bodyEcho.wetMix = room * .32f;

        bool flying = airTime > .065f;
        float ground = (gear == 0 && !falling) || flying || tent ? 0f : gameGain * Mathf.Sqrt(speedGain);
        float crisp = mat == 3 ? 1f : mat == 2 ? .56f : mat == 1 ? .065f : .28f;
        float pitch = (.74f + airSpeed * .69f) * (gear == 2 ? .82f : 1f);
        float scrape = .045f + .17f * crisp + slip * .18f + Mathf.Abs(edge)*.066f + brake*.055f;
        float contact = falling ? .14f : gear==3 ? .43f : 1f;
        runners.panStereo=Mathf.Lerp(runners.panStereo,edge*.18f,fast);
        edges.panStereo=Mathf.Lerp(edges.panStereo,-edge*.26f,fast);
        Layer(runners,ground*contact*(mat==1 ? .14f : .255f),pitch,fast);
        Layer(powder,ground*(falling?.38f:mat==1?.29f:.069f),pitch*(falling?.68f:.87f),fast);
        Layer(edges,ground*scrape*contact,pitch*(.7f+crisp*.65f),fast);
        Layer(grit,ground*(mat==4?.29f:gear==3?.145f:.064f),pitch*.86f,fast);
        ignition.volume=gearbox.volume=straps.volume=swish.volume=gameGain;
        Drivetrain(dt, gear==Movement.Sled && !tent && !falling,paused,push,gameGain,ground,speed);
        interfaceSounds.volume = masterGain;
        body.volume = feet.volume = equipment.volume = gameGain;
        if (flightFade <= 0) actor.volume = gameGain;
        if (!paused && !tent)
        {
            Footfalls(dt, gear, mat, speed, push, flying);
            Reactions(dt, airTime, impact, land, gear);
            SurfaceTransients(dt,gear,mat,speed,slip,flying);
        }
        else
        {
            poleActive = false;
        }
        previousSlip = slip;
        previousCrash = crashSerial;
        previousImpact = impact;
        previousLanding = land;
    }
}

