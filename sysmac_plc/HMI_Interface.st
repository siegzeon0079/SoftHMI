(*
  Sysmac Studio v1.30 — Structured Text POU: HMI_Interface
  Target PLC: Omron NJ301-1100
  Servo Drive: Accurax G5 EtherCAT (R88D-KN02H-ECT) + R88M-K20030H-BS2
  Axis Variable: MC_Axis000 (_sAXIS_REF)
  Matches Section0 test ladder variables & interlocks.

  Local VAR Declarations (add to POU Local Variables table in Sysmac Studio):
    pwr1      : MC_Power;
    fbReset   : MC_Reset;
    fbStop    : MC_Stop;
    fbImmStop : MC_ImmediateStop;
    HM        : MC_Home;
    fbJog     : MC_MoveJog;
    mvr       : MC_MoveRelative;
    fbMoveAbs : MC_MoveAbsolute;
    wdTon     : TON;      // watchdog timeout timer
    wd_last   : UDINT;    // previous heartbeat value
    wd_changed: BOOL;
    wd_armed  : BOOL;     // latched at first heartbeat change
    wd_trip   : BOOL;
    cmdOk     : BOOL;     // motion permissive (no watchdog trip, no stop, no E-Stop)
    paramsValid : BOOL;   // TRUE only when all HMI_Param_* are finite and within range
    chkNan      : BOOL;   // CheckReal Nan output
    chkPosInf   : BOOL;   // CheckReal PosInfinite output
    chkNegInf   : BOOL;   // CheckReal NegInfinite output
    decelFinite : BOOL;   // TRUE when HMI_Param_Decel is finite (used by stopDecel)
    sdoWrArmed  : BOOL;   // latches new SDO write request when fbCoEWrite is not busy
    rtHome    : R_TRIG;   // rising-edge detector for HMI_Cmd_Home
    rtMoveRel : R_TRIG;   // rising-edge detector for HMI_Cmd_MoveRel
    rtMoveAbs : R_TRIG;   // rising-edge detector for HMI_Cmd_MoveAbs
    mvr_D     : BOOL;
    mvr_Bsy   : BOOL;
    mvr_Actv  : BOOL;
    mvr_Ca    : BOOL;
    mvr_Err   : BOOL;
    mvr_ErrID : WORD;
    mva_D     : BOOL;
    mva_Bsy   : BOOL;
    mva_Actv  : BOOL;
    mva_Ca    : BOOL;
    mva_Err   : BOOL;
    mva_ErrID : WORD;
    // Optional Section 9 (CoE SDO Parameter Reader / Writer):
    fbCoERead  : EC_CoESDORead;
    fbCoEWrite : EC_CoESDOWrite;
    sdoObj     : _sSDO_ACCESS;
    sdoBuf     : DINT;
    sdoWrBuf   : DINT;
  Local CONSTANTs (numeric values unchanged pending Gate A2/A4 live unit sign-off):
    TRAVEL_LIMIT : LREAL := 131072000.0; // +/- pls (NOTE: 20-bit encoder is 1,048,576 counts/rev = 262,144 A/B cycles/rev x 4; pending Gate A2 live unit verification)
    MAX_VEL      : LREAL := 13107200.0;  // pls/s   (NOTE: 20-bit encoder is 1,048,576 counts/rev = 262,144 A/B cycles/rev x 4; pending Gate A2/A4 live unit verification)
    WD_TIMEOUT   : TIME  := T#1s;

  Global Variables added for watchdog (Publish Only):
    HMI_Heartbeat         : UDINT -- written by SoftHMI every 100 ms
    HMI_Sts_WdTrip        : BOOL  -- PLC watchdog tripped
    HMI_Sts_TravelBlocked : BOOL  -- move refused by PLC travel clamp
    HMI_Sts_EStop         : BOOL  -- optional hardwired E-Stop status (TRUE = active)

  UNVERIFIED ON HARDWARE: this logic has only been reviewed offline.
*)

// ---------------------------------------------------------------------------
// 0. HMI Watchdog: stale heartbeat => stop axis, drop momentary commands
// ---------------------------------------------------------------------------
wd_changed := HMI_Heartbeat <> wd_last;
wd_last    := HMI_Heartbeat;
IF wd_changed THEN
    wd_armed := TRUE;
END_IF;
wdTon(IN := wd_armed AND NOT wd_changed, PT := WD_TIMEOUT);
wd_trip := wd_armed AND wdTon.Q;
HMI_Sts_WdTrip := wd_trip;
cmdOk := NOT wd_trip AND NOT HMI_Cmd_Stop AND NOT HMI_Sts_EStop;

IF wd_trip OR HMI_Sts_EStop THEN
    // Prevent a stale latched command, startpg, servo enable, or SDO write from persisting across trip/recovery
    startpg          := FALSE;
    HMI_Cmd_ServoOn  := FALSE;
    HMI_Cmd_JogFwd   := FALSE;
    HMI_Cmd_JogRev   := FALSE;
    HMI_Cmd_MoveRel  := FALSE;
    HMI_Cmd_MoveAbs  := FALSE;
    HMI_Cmd_Home     := FALSE;
    HMI_SDO_WriteReq := FALSE;
END_IF;

rtHome(CLK := HMI_Cmd_Home);
rtMoveRel(CLK := HMI_Cmd_MoveRel);
rtMoveAbs(CLK := HMI_Cmd_MoveAbs);

// ---------------------------------------------------------------------------
// 1. Section0 Rung 0-1: Master Control & Drive Ready Interlock
// ---------------------------------------------------------------------------
HMI_Sts_DrvReady := MC_Axis000.DrvStatus.Ready;
Lock1 := mc_en AND MC_Axis000.DrvStatus.Ready AND (startpg OR HMI_Cmd_ServoOn);

// ---------------------------------------------------------------------------
// 2. Section0 Rung 2: Servo Power (pwr1) & Fault Reset
// ---------------------------------------------------------------------------
pwr1(
    Axis    := MC_Axis000,
    Enable  := Lock1 AND NOT MC_Axis000.MFaultLvl.Active AND NOT MC_Axis000.DrvStatus.DrvAlarm AND NOT wd_trip AND NOT HMI_Sts_EStop,
    Status  => pwr_Status,
    Busy    => Pwr_Bsy,
    Error   => Pwr_Err,
    ErrorID => Pwr_ErrID
);

fbReset(
    Axis    := MC_Axis000,
    Execute := HMI_Cmd_Reset AND NOT wd_trip AND NOT HMI_Sts_EStop
);

// Validate motion parameters with Omron CheckReal (W502 4-parameter syntax) BEFORE any range checks.
// Refuse invalid motion commands (paramsValid := FALSE) instead of silently substituting fallbacks.
paramsValid := TRUE;

CheckReal(In := HMI_Param_TargetVel, Nan => chkNan, PosInfinite => chkPosInf, NegInfinite => chkNegInf);
IF chkNan OR chkPosInf OR chkNegInf THEN paramsValid := FALSE; END_IF;

CheckReal(In := HMI_Param_Accel, Nan => chkNan, PosInfinite => chkPosInf, NegInfinite => chkNegInf);
IF chkNan OR chkPosInf OR chkNegInf THEN paramsValid := FALSE; END_IF;

CheckReal(In := HMI_Param_Decel, Nan => chkNan, PosInfinite => chkPosInf, NegInfinite => chkNegInf);
decelFinite := NOT (chkNan OR chkPosInf OR chkNegInf);
IF NOT decelFinite THEN paramsValid := FALSE; END_IF;

CheckReal(In := HMI_Param_Jerk, Nan => chkNan, PosInfinite => chkPosInf, NegInfinite => chkNegInf);
IF chkNan OR chkPosInf OR chkNegInf THEN paramsValid := FALSE; END_IF;

CheckReal(In := HMI_Param_TargetPos, Nan => chkNan, PosInfinite => chkPosInf, NegInfinite => chkNegInf);
IF chkNan OR chkPosInf OR chkNegInf THEN paramsValid := FALSE; END_IF;

IF paramsValid THEN
    IF (HMI_Param_TargetVel <= LREAL#0.0) OR (HMI_Param_TargetVel > MAX_VEL) THEN
        paramsValid := FALSE;
    END_IF;
    IF (HMI_Param_Accel <= LREAL#0.0) OR (HMI_Param_Decel <= LREAL#0.0) THEN
        paramsValid := FALSE;
    END_IF;
    IF HMI_Param_Jerk < LREAL#0.0 THEN
        paramsValid := FALSE;
    END_IF;
END_IF;

IF paramsValid THEN
    cmdVel   := HMI_Param_TargetVel;
    cmdAccel := HMI_Param_Accel;
    cmdDecel := HMI_Param_Decel;
    cmdJerk  := HMI_Param_Jerk;
ELSE
    cmdVel   := LREAL#0.0;
    cmdAccel := LREAL#0.0;
    cmdDecel := LREAL#0.0;
    cmdJerk  := LREAL#0.0;
END_IF;

// Keep stopDecel safe even if HMI_Param_Decel is NaN/Inf or invalid so controlled stop still decelerates.
stopDecel := LREAL#1000.0;
IF decelFinite THEN
    IF HMI_Param_Decel >= LREAL#1000.0 THEN
        stopDecel := HMI_Param_Decel * LREAL#2.0;
    END_IF;
END_IF;

// ---------------------------------------------------------------------------
// 3. Two-Path Controlled Stop (overrides active motion, W508 §3-139 to §3-152)
//    - Normal path (NOT ErrorStop): MC_Stop decelerates smoothly.
//    - ErrorStop path (ErrorStop TRUE): MC_ImmediateStop executes immediate stop
//      because MC_Stop cannot execute while MC_Axis000.Status.ErrorStop is TRUE.
// ---------------------------------------------------------------------------
fbStop(
    Axis         := MC_Axis000,
    Execute      := (HMI_Cmd_Stop OR wd_trip OR HMI_Sts_EStop) AND NOT MC_Axis000.Status.ErrorStop,
    Deceleration := stopDecel,
    Jerk         := LREAL#0.0,
    BufferMode   := _eMC_BUFFER_MODE#_mcAborting
);

fbImmStop(
    Axis    := MC_Axis000,
    Execute := (HMI_Cmd_Stop OR wd_trip OR HMI_Sts_EStop) AND MC_Axis000.Status.ErrorStop
);

// ---------------------------------------------------------------------------
// 4. Section0 Rung 4: Homing (HM)
// ---------------------------------------------------------------------------
HM(
    Axis           := MC_Axis000,
    Execute        := rtHome.Q AND pwr_Status AND NOT pwr_homed AND cmdOk,
    Done           => Hm_D,
    Busy           => Hm_bsy,
    CommandAborted => Hm_Ca,
    Error          => Hm_Err,
    ErrorID        => Hm_ErrID
);

// ---------------------------------------------------------------------------
// 5. Manual Jog (MC_MoveJog — Positive / Negative interlocked)
// ---------------------------------------------------------------------------
fbJog(
    Axis           := MC_Axis000,
    PositiveEnable := HMI_Cmd_JogFwd AND NOT HMI_Cmd_JogRev AND pwr_Status AND cmdOk AND paramsValid AND (MC_Axis000.Act.Pos < TRAVEL_LIMIT),
    NegativeEnable := HMI_Cmd_JogRev AND NOT HMI_Cmd_JogFwd AND pwr_Status AND cmdOk AND paramsValid AND (MC_Axis000.Act.Pos > -TRAVEL_LIMIT),
    // Cap commanded velocity at MAX_VEL (numeric value unchanged pending Gate A2/A4 live unit verification)
    Velocity       := cmdVel,
    Acceleration   := cmdAccel,
    Deceleration   := cmdDecel
);

// ---------------------------------------------------------------------------
// 6. Section0 Rung 5: Relative Move (mvr)
// ---------------------------------------------------------------------------
mvr(
    Axis           := MC_Axis000,
    // Only a rising edge on HMI_Cmd_MoveRel starts a move. Do NOT OR in Hm_D: it stays TRUE after homing
    // and would auto-start a relative move.
    Execute        := rtMoveRel.Q AND pwr_Status AND cmdOk AND paramsValid
                      AND (ABS(MC_Axis000.Act.Pos + HMI_Param_TargetPos) <= TRAVEL_LIMIT),
    Distance       := HMI_Param_TargetPos,
    // Cap commanded velocity at MAX_VEL (numeric value unchanged pending Gate A2/A4 live unit verification)
    Velocity       := cmdVel,
    Acceleration   := cmdAccel,
    Deceleration   := cmdDecel,
    Jerk           := cmdJerk,
    BufferMode     := _eMC_BUFFER_MODE#_mcAborting,
    Done           => mvr_D,
    Busy           => mvr_Bsy,
    Active         => mvr_Actv,
    CommandAborted => mvr_Ca,
    Error          => mvr_Err,
    ErrorID        => mvr_ErrID
);

fbMoveAbs(
    Axis           := MC_Axis000,
    Execute        := rtMoveAbs.Q AND pwr_Status AND cmdOk AND paramsValid
                      AND (ABS(HMI_Param_TargetPos) <= TRAVEL_LIMIT),
    Position       := HMI_Param_TargetPos,
    // Cap commanded velocity at MAX_VEL (numeric value unchanged pending Gate A2/A4 live unit verification)
    Velocity       := cmdVel,
    Acceleration   := cmdAccel,
    Deceleration   := cmdDecel,
    Jerk           := cmdJerk,
    Direction      := _eMC_DIRECTION#_mcNoDirection, // Linear mode (use _eMC_DIRECTION#_mcShortestWay for Rotary)
    BufferMode     := _eMC_BUFFER_MODE#_mcAborting,
    Done           => mva_D,
    Busy           => mva_Bsy,
    Active         => mva_Actv,
    CommandAborted => mva_Ca,
    Error          => mva_Err,
    ErrorID        => mva_ErrID
);

mv_D    := mvr_D OR mva_D;
mv_Bsy  := mvr_Bsy OR mva_Bsy;
mv_Actv := mvr_Actv OR mva_Actv;
mv_Ca   := mvr_Ca OR mva_Ca;
mv_Err  := mvr_Err OR mva_Err;
IF mva_Err THEN
    mv_ErrID := mva_ErrID;
ELSIF mvr_Err THEN
    mv_ErrID := mvr_ErrID;
ELSE
    mv_ErrID := 16#0000;
END_IF;

// ---------------------------------------------------------------------------
// 7. Telemetry & Axis Status Feedback -> SoftHMI (100 ms CIP Poll)
// ---------------------------------------------------------------------------
HMI_Act_Pos        := MC_Axis000.Act.Pos;
HMI_Act_Vel        := MC_Axis000.Act.Vel;
HMI_Act_Torque     := MC_Axis000.Act.Trq;
HMI_Act_FollowErr  := MC_Axis000.Cmd.Pos - MC_Axis000.Act.Pos;
pwr_homed          := MC_Axis000.Details.Homed;
HMI_Sts_Busy       := MC_Axis000.Status.Discrete OR MC_Axis000.Status.Continuous OR Hm_bsy;
HMI_Sts_AxisError  := MC_Axis000.MFaultLvl.Active;
HMI_Sts_DriveFault := MC_Axis000.DrvStatus.DrvAlarm;
HMI_Sts_ErrorID    := MC_Axis000.MFaultLvl.Code;
HMI_Sts_TravelBlocked := (HMI_Cmd_MoveRel AND (ABS(MC_Axis000.Act.Pos + HMI_Param_TargetPos) > TRAVEL_LIMIT))
                          OR (HMI_Cmd_MoveAbs AND (ABS(HMI_Param_TargetPos) > TRAVEL_LIMIT));
HMI_Sts_PLCRun     := TRUE;
HMI_Sts_ECATOk     := _EC_PDActive AND (_EC_ErrSta = 16#0000);
HMI_Sts_DrvMainPwr := MC_Axis000.DrvStatus.MainPower;
HMI_Sts_DrvPOT     := MC_Axis000.DrvStatus.P_OT;
HMI_Sts_DrvNOT     := MC_Axis000.DrvStatus.N_OT;
// Optional: map physical safety relay / STO input (TRUE = E-Stop open/active):
// HMI_Sts_EStop   := NOT Safety_EStop_OK;

// ---------------------------------------------------------------------------
// 9. Optional Accurax G5 CoE SDO Parameter Reader (EC_CoESDORead)
//    UNVERIFIED ON HARDWARE — requires SDO_Mailbox_GlobalVariables.tsv
// ---------------------------------------------------------------------------
IF NOT fbCoERead.Busy AND NOT fbCoEWrite.Busy THEN
    sdoObj.Index            := HMI_SDO_Index;
    sdoObj.Subindex         := HMI_SDO_SubIndex;
    sdoObj.IsCompleteAccess := FALSE;
    sdoWrBuf                := HMI_SDO_WriteData;
END_IF;
IF NOT HMI_SDO_ReadReq AND NOT fbCoERead.Busy THEN
    // Clear upper bytes before 1-byte / 2-byte CoE SDO reads
    sdoBuf := 0;
END_IF;
fbCoERead(
    Execute := HMI_SDO_ReadReq AND NOT HMI_SDO_WriteReq AND NOT fbCoEWrite.Busy,
    NodeAdr := HMI_SDO_NodeAdr,
    SdoObj  := sdoObj,
    ReadDat := sdoBuf,
    Done    => HMI_SDO_Done,
    Error   => HMI_SDO_Err
);
IF HMI_SDO_Done THEN
    HMI_SDO_Data := sdoBuf;
END_IF;
// Optional String SDO Extension (Drive Scanner 1008h Device Name / 100Ah SW Version):
//   If you also publish HMI_SDO_StrData : STRING[32], copy string-typed SDO responses
//   into HMI_SDO_StrData when HMI_SDO_Done is TRUE. SoftHMI's Drive Scanner works out
//   of the box without it by resolving the G5 model from 1018:02 Product Code (DINT).

// ---------------------------------------------------------------------------
// 9b. Optional Accurax G5 CoE SDO Parameter Writer (EC_CoESDOWrite)
//     UNVERIFIED ON HARDWARE — requires SDO_Mailbox_GlobalVariables.tsv
//     W502 note: EC_CoESDOWrite.Execute is rising-edge triggered and should
//     remain TRUE while Busy is TRUE to complete Done/Error handshaking.
//     Therefore NOT fbCoEWrite.Busy gates arming a NEW request (sdoWrArmed),
//     while safety interlocks (NOT pwr_Status, NOT wd_trip, NOT HMI_Sts_EStop)
//     and read exclusion always gate Execute immediately.
// ---------------------------------------------------------------------------
IF NOT HMI_SDO_WriteReq THEN
    sdoWrArmed := FALSE;
ELSIF NOT fbCoEWrite.Busy THEN
    sdoWrArmed := NOT HMI_SDO_ReadReq AND NOT fbCoERead.Busy AND NOT pwr_Status AND NOT wd_trip AND NOT HMI_Sts_EStop;
END_IF;

fbCoEWrite(
    Execute  := sdoWrArmed AND NOT HMI_SDO_ReadReq AND NOT fbCoERead.Busy AND NOT pwr_Status AND NOT wd_trip AND NOT HMI_Sts_EStop,
    NodeAdr  := HMI_SDO_NodeAdr,
    SdoObj   := sdoObj,
    WriteDat := sdoWrBuf,
    Done     => HMI_SDO_WriteDone,
    Error    => HMI_SDO_WriteErr
);
