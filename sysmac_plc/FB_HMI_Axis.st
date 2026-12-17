(*
  Sysmac Studio v1.30 — Reusable Function Block: FB_HMI_Axis
  Target PLC: Omron NJ301-1100 + Accurax G5 EtherCAT Servo Drive
  Compatible with SoftHMI Multi-Axis Tag Prefixing (Axis 0 = HMI_*, Axis N = HMI_AxN_*)

  Omron W508 Motion Control Rules Enforced:
  - MC_MoveJog has NO Jerk or InVelocity pins.
  - Rising-edge R_TRIG on Home / MoveRel / MoveAbs prevents re-triggering on held BOOLs.
  - Travel limit clamp sets Sts_TravelBlocked without fault-locking the axis.
*)

FUNCTION_BLOCK FB_HMI_Axis
VAR_IN_OUT
    Axis : _sAXIS_REF;
END_VAR
VAR_INPUT
    StationLock1     : BOOL;
    WdTrip           : BOOL;
    EStop            : BOOL;
    TravelLimit      : LREAL := 5000000.0;
    MaxVel           : LREAL := 500000.0;
    Cmd_ServoOn      : BOOL;
    Cmd_Reset        : BOOL;
    Cmd_Home         : BOOL;
    Cmd_Stop         : BOOL;
    Cmd_JogFwd       : BOOL;
    Cmd_JogRev       : BOOL;
    Cmd_MoveRel      : BOOL;
    Cmd_MoveAbs      : BOOL;
    Param_TargetPos  : LREAL := 500000.0;
    Param_TargetVel  : LREAL := 500000.0;
    Param_Accel      : LREAL := 500.0;
    Param_Decel      : LREAL := 500.0;
    Param_Jerk       : LREAL := 0.0;
END_VAR
VAR_OUTPUT
    Act_Pos           : LREAL;
    Act_Vel           : LREAL;
    Act_Torque        : LREAL;
    Act_FollowErr     : LREAL;
    Sts_DrvReady      : BOOL;
    Sts_DrvMainPwr    : BOOL;
    Sts_DrvPOT        : BOOL;
    Sts_DrvNOT        : BOOL;
    Sts_ServoOn       : BOOL;
    Sts_Homed         : BOOL;
    Sts_Busy          : BOOL;
    Sts_AxisError     : BOOL;
    Sts_DriveFault    : BOOL;
    Sts_ErrorID       : WORD;
    Sts_TravelBlocked : BOOL;
    Sts_PwrBusy       : BOOL;
    Sts_PwrErr        : BOOL;
    Sts_PwrErrID      : WORD;
    Sts_HomeDone      : BOOL;
    Sts_HomeBusy      : BOOL;
    Sts_HomeAborted   : BOOL;
    Sts_HomeErr       : BOOL;
    Sts_HomeErrID     : WORD;
    Sts_MoveDone      : BOOL;
    Sts_MoveBusy      : BOOL;
    Sts_MoveActive    : BOOL;
    Sts_MoveAborted   : BOOL;
    Sts_MoveErr       : BOOL;
    Sts_MoveErrID     : WORD;
END_VAR
VAR
    fbPower   : MC_Power;
    fbReset   : MC_Reset;
    fbStop    : MC_Stop;
    fbHome    : MC_Home;
    fbJog     : MC_MoveJog;
    fbMoveRel : MC_MoveRelative;
    fbMoveAbs : MC_MoveAbsolute;
    rtHome    : R_TRIG;
    rtMoveRel : R_TRIG;
    rtMoveAbs : R_TRIG;
    cmdOk     : BOOL;
    mvrDone   : BOOL;
    mvrBusy   : BOOL;
    mvrActv   : BOOL;
    mvrCa     : BOOL;
    mvrErr    : BOOL;
    mvrErrID  : WORD;
    mvaDone   : BOOL;
    mvaBusy   : BOOL;
    mvaActv   : BOOL;
    mvaCa     : BOOL;
    mvaErr    : BOOL;
    mvaErrID  : WORD;
END_VAR

cmdOk := NOT WdTrip AND NOT Cmd_Stop AND NOT EStop;
Sts_DrvReady   := Axis.DrvStatus.Ready;
Sts_DrvMainPwr := Axis.DrvStatus.MainPower;
Sts_DrvPOT     := Axis.DrvStatus.P_OT;
Sts_DrvNOT     := Axis.DrvStatus.N_OT;

rtHome(CLK := Cmd_Home);
rtMoveRel(CLK := Cmd_MoveRel);
rtMoveAbs(CLK := Cmd_MoveAbs);

fbPower(
    Axis    := Axis,
    Enable  := StationLock1 AND Cmd_ServoOn AND NOT WdTrip AND NOT EStop
               AND NOT Axis.MFaultLvl.Active AND NOT Axis.DrvStatus.DrvAlarm,
    Status  => Sts_ServoOn,
    Busy    => Sts_PwrBusy,
    Error   => Sts_PwrErr,
    ErrorID => Sts_PwrErrID
);

fbReset(
    Axis    := Axis,
    Execute := Cmd_Reset
);

fbStop(
    Axis         := Axis,
    Execute      := Cmd_Stop OR WdTrip OR EStop,
    Deceleration := MAX(LREAL#1000.0, ABS(Param_Decel) * LREAL#2.0),
    Jerk         := LREAL#0.0,
    BufferMode   := _eMC_BUFFER_MODE#_mcAborting
);

fbHome(
    Axis           := Axis,
    Execute        := rtHome.Q AND Sts_ServoOn AND NOT Sts_Homed AND cmdOk,
    Done           => Sts_HomeDone,
    Busy           => Sts_HomeBusy,
    CommandAborted => Sts_HomeAborted,
    Error          => Sts_HomeErr,
    ErrorID        => Sts_HomeErrID
);

fbJog(
    Axis           := Axis,
    PositiveEnable := Cmd_JogFwd AND NOT Cmd_JogRev AND Sts_ServoOn AND cmdOk AND (Axis.Act.Pos < TravelLimit),
    NegativeEnable := Cmd_JogRev AND NOT Cmd_JogFwd AND Sts_ServoOn AND cmdOk AND (Axis.Act.Pos > -TravelLimit),
    Velocity       := LIMIT(LREAL#1.0, ABS(Param_TargetVel), MaxVel),
    Acceleration   := MAX(LREAL#1.0, ABS(Param_Accel)),
    Deceleration   := MAX(LREAL#1.0, ABS(Param_Decel))
);

fbMoveRel(
    Axis           := Axis,
    Execute        := rtMoveRel.Q AND Sts_ServoOn AND cmdOk
                      AND (ABS(Axis.Act.Pos + Param_TargetPos) <= TravelLimit),
    Distance       := Param_TargetPos,
    Velocity       := LIMIT(LREAL#1.0, ABS(Param_TargetVel), MaxVel),
    Acceleration   := MAX(LREAL#1.0, ABS(Param_Accel)),
    Deceleration   := MAX(LREAL#1.0, ABS(Param_Decel)),
    Jerk           := MAX(LREAL#0.0, Param_Jerk),
    BufferMode     := _eMC_BUFFER_MODE#_mcAborting,
    Done           => mvrDone,
    Busy           => mvrBusy,
    Active         => mvrActv,
    CommandAborted => mvrCa,
    Error          => mvrErr,
    ErrorID        => mvrErrID
);

fbMoveAbs(
    Axis           := Axis,
    Execute        := rtMoveAbs.Q AND Sts_ServoOn AND Sts_Homed AND cmdOk
                      AND (ABS(Param_TargetPos) <= TravelLimit),
    Position       := Param_TargetPos,
    Velocity       := LIMIT(LREAL#1.0, ABS(Param_TargetVel), MaxVel),
    Acceleration   := MAX(LREAL#1.0, ABS(Param_Accel)),
    Deceleration   := MAX(LREAL#1.0, ABS(Param_Decel)),
    Jerk           := MAX(LREAL#0.0, Param_Jerk),
    Direction      := _eMC_DIRECTION#_mcNoDirection,
    BufferMode     := _eMC_BUFFER_MODE#_mcAborting,
    Done           => mvaDone,
    Busy           => mvaBusy,
    Active         => mvaActv,
    CommandAborted => mvaCa,
    Error          => mvaErr,
    ErrorID        => mvaErrID
);

Act_Pos       := Axis.Act.Pos;
Act_Vel       := Axis.Act.Vel;
Act_Torque    := Axis.Act.Trq;
Act_FollowErr := Axis.Cmd.Pos - Axis.Act.Pos;

Sts_Homed      := Axis.Details.Homed;
Sts_Busy       := Axis.Status.Discrete OR Axis.Status.Continuous OR fbHome.Busy;
Sts_AxisError  := Axis.MFaultLvl.Active;
Sts_DriveFault := Axis.DrvStatus.DrvAlarm;
Sts_ErrorID    := Axis.MFaultLvl.Code;

Sts_MoveDone    := mvrDone OR mvaDone;
Sts_MoveBusy    := mvrBusy OR mvaBusy;
Sts_MoveActive  := mvrActv OR mvaActv;
Sts_MoveAborted := mvrCa OR mvaCa;
Sts_MoveErr     := mvrErr OR mvaErr;
IF mvaErr THEN
    Sts_MoveErrID := mvaErrID;
ELSE
    Sts_MoveErrID := mvrErrID;
END_IF;

Sts_TravelBlocked :=
    (Cmd_JogFwd AND (Axis.Act.Pos >= TravelLimit))
    OR (Cmd_JogRev AND (Axis.Act.Pos <= -TravelLimit))
    OR (rtMoveRel.Q AND (ABS(Axis.Act.Pos + Param_TargetPos) > TravelLimit))
    OR (rtMoveAbs.Q AND (ABS(Param_TargetPos) > TravelLimit));
END_FUNCTION_BLOCK
