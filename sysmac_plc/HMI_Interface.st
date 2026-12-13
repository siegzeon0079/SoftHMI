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
    HM        : MC_Home;
    fbJog     : MC_MoveJog;
    mvr       : MC_MoveRelative;
    fbMoveAbs : MC_MoveAbsolute;
*)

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
    Enable  := Lock1 AND NOT MC_Axis000.MFaultLvl.Active AND NOT MC_Axis000.DrvStatus.DrvAlarm,
    Status  => pwr_Status,
    Busy    => Pwr_Bsy,
    Error   => Pwr_Err,
    ErrorID => Pwr_ErrID
);

fbReset(
    Axis    := MC_Axis000,
    Execute := HMI_Cmd_Reset,
    Done    => ,
    Busy    => ,
    Error   => ,
    ErrorID =>
);

// ---------------------------------------------------------------------------
// 3. Controlled Stop (overrides active motion)
// ---------------------------------------------------------------------------
fbStop(
    Axis           := MC_Axis000,
    Execute        := HMI_Cmd_Stop,
    Deceleration   := MAX(1000.0, ABS(HMI_Param_Decel) * 2.0),
    Jerk           := 0.0,
    Done           => ,
    Busy           => ,
    CommandAborted => ,
    Error          => ,
    ErrorID        =>
);

// ---------------------------------------------------------------------------
// 4. Section0 Rung 4: Homing (HM)
// ---------------------------------------------------------------------------
HM(
    Axis           := MC_Axis000,
    Execute        := HMI_Cmd_Home AND pwr_Status AND NOT pwr_homed AND NOT HMI_Cmd_Stop,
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
    PositiveEnable := HMI_Cmd_JogFwd AND NOT HMI_Cmd_JogRev AND pwr_Status AND NOT HMI_Cmd_Stop,
    NegativeEnable := HMI_Cmd_JogRev AND NOT HMI_Cmd_JogFwd AND pwr_Status AND NOT HMI_Cmd_Stop,
    // Cap commanded velocity at 500,000 pls/s (= 3,000 RPM @ 10,000 pls/rev for R88M-K20030H-BS2; adjust if gear ratio differs)
    Velocity       := MIN(500000.0, ABS(HMI_Param_TargetVel)),
    Acceleration   := MAX(1.0, ABS(HMI_Param_Accel)),
    Deceleration   := MAX(1.0, ABS(HMI_Param_Decel)),
    Jerk           := MAX(0.0, HMI_Param_Jerk),
    InVelocity     => ,
    Busy           => ,
    CommandAborted => ,
    Error          => ,
    ErrorID        =>
);

// ---------------------------------------------------------------------------
// 6. Section0 Rung 5: Relative Move (mvr)
// ---------------------------------------------------------------------------
mvr(
    Axis           := MC_Axis000,
    Execute        := (Hm_D OR HMI_Cmd_MoveRel) AND pwr_Status AND NOT HMI_Cmd_Stop,
    Distance       := HMI_Param_TargetPos,
    // Cap commanded velocity at 500,000 pls/s (= 3,000 RPM @ 10,000 pls/rev for R88M-K20030H-BS2; adjust if gear ratio differs)
    Velocity       := MIN(500000.0, ABS(HMI_Param_TargetVel)),
    Acceleration   := MAX(1.0, ABS(HMI_Param_Accel)),
    Deceleration   := MAX(1.0, ABS(HMI_Param_Decel)),
    Jerk           := MAX(0.0, HMI_Param_Jerk),
    BufferMode     := _mcAborting,
    Done           => mv_D,
    Busy           => mv_Bsy,
    Active         => mv_Actv,
    CommandAborted => mv_Ca,
    Error          => mv_Err,
    ErrorID        => mv_ErrID
);

fbMoveAbs(
    Axis           := MC_Axis000,
    Execute        := HMI_Cmd_MoveAbs AND pwr_Status AND NOT HMI_Cmd_Stop,
    Position       := HMI_Param_TargetPos,
    // Cap commanded velocity at 500,000 pls/s (= 3,000 RPM @ 10,000 pls/rev for R88M-K20030H-BS2; adjust if gear ratio differs)
    Velocity       := MIN(500000.0, ABS(HMI_Param_TargetVel)),
    Acceleration   := MAX(1.0, ABS(HMI_Param_Accel)),
    Deceleration   := MAX(1.0, ABS(HMI_Param_Decel)),
    Jerk           := MAX(0.0, HMI_Param_Jerk),
    Direction      := _mcShortestWay,
    BufferMode     := _mcAborting,
    Done           => ,
    Busy           => ,
    Active         => ,
    CommandAborted => ,
    Error          => ,
    ErrorID        =>
);

// ---------------------------------------------------------------------------
// 7. Telemetry & Axis Status Feedback -> SoftHMI (100 ms CIP Poll)
// ---------------------------------------------------------------------------
HMI_Act_Pos        := MC_Axis000.Act.Pos;
HMI_Act_Vel        := MC_Axis000.Act.Vel;
HMI_Act_Torque     := MC_Axis000.Act.Trq;
pwr_homed          := MC_Axis000.Details.Homed;
HMI_Sts_Busy       := MC_Axis000.Status.Discrete OR MC_Axis000.Status.Continuous OR MC_Axis000.Details.Homing;
HMI_Sts_AxisError  := MC_Axis000.MFaultLvl.Active;
HMI_Sts_DriveFault := MC_Axis000.DrvStatus.DrvAlarm;
HMI_Sts_ErrorID    := MC_Axis000.MFaultLvl.Code;
HMI_Sts_PLCRun     := TRUE;
HMI_Sts_ECATOk     := NOT _EC_ErrFlag;
HMI_Sts_DrvMainPwr := MC_Axis000.DrvStatus.MainPower;
HMI_Sts_DrvPOT     := MC_Axis000.DrvStatus.P_OT;
HMI_Sts_DrvNOT     := MC_Axis000.DrvStatus.N_OT;
