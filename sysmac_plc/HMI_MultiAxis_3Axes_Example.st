(*
  Sysmac Studio v1.30 — 3-Axis Program POU Example: HMI_MultiAxis_3Axes
  Uses FB_HMI_Axis for MC_Axis000 (HMI_*), MC_Axis001 (HMI_Ax1_*), MC_Axis002 (HMI_Ax2_*).
  Generate the matching Global Variable TSV offline with:
    python tools/smc2_tool.py gen-multiaxis --axes 3 -o sysmac_plc/MultiAxis_3Axes_GlobalVariables.tsv

  Local VAR Declarations:
    fbAx0, fbAx1, fbAx2 : FB_HMI_Axis;
    wdTon               : TON;
    wd_last             : UDINT;
    wd_changed          : BOOL;
    wd_armed            : BOOL;
    wd_trip             : BOOL;
*)

// ---------------------------------------------------------------------------
// 0. Shared Station Watchdog & Master Control
// ---------------------------------------------------------------------------
wd_changed := HMI_Heartbeat <> wd_last;
wd_last    := HMI_Heartbeat;
IF wd_changed THEN
    wd_armed := TRUE;
END_IF;
wdTon(IN := wd_armed AND NOT wd_changed, PT := T#1s);
wd_trip := wd_armed AND wdTon.Q;
HMI_Sts_WdTrip := wd_trip;
HMI_Sts_PLCRun := TRUE;

HMI_Sts_Lock1 := HMI_Cmd_MCEnable AND (HMI_Cmd_StartPg OR HMI_Cmd_ServoOn OR HMI_Ax1_Cmd_ServoOn OR HMI_Ax2_Cmd_ServoOn);

IF wd_trip OR HMI_Sts_EStop THEN
    HMI_Cmd_ServoOn := FALSE;  HMI_Cmd_JogFwd := FALSE;  HMI_Cmd_JogRev := FALSE;
    HMI_Cmd_MoveRel := FALSE;  HMI_Cmd_MoveAbs := FALSE; HMI_Cmd_Home := FALSE;
    HMI_Ax1_Cmd_ServoOn := FALSE; HMI_Ax1_Cmd_JogFwd := FALSE; HMI_Ax1_Cmd_JogRev := FALSE;
    HMI_Ax1_Cmd_MoveRel := FALSE; HMI_Ax1_Cmd_MoveAbs := FALSE; HMI_Ax1_Cmd_Home := FALSE;
    HMI_Ax2_Cmd_ServoOn := FALSE; HMI_Ax2_Cmd_JogFwd := FALSE; HMI_Ax2_Cmd_JogRev := FALSE;
    HMI_Ax2_Cmd_MoveRel := FALSE; HMI_Ax2_Cmd_MoveAbs := FALSE; HMI_Ax2_Cmd_Home := FALSE;
END_IF;

// ---------------------------------------------------------------------------
// 1. Axis 0 (MC_Axis000 -> unprefixed HMI_* globals)
// ---------------------------------------------------------------------------
fbAx0(
    Axis            := MC_Axis000,
    StationLock1    := HMI_Sts_Lock1,
    WdTrip          := wd_trip,
    EStop           := HMI_Sts_EStop,
    Cmd_ServoOn     := HMI_Cmd_ServoOn,
    Cmd_Reset       := HMI_Cmd_Reset,
    Cmd_Home        := HMI_Cmd_Home,
    Cmd_Stop        := HMI_Cmd_Stop,
    Cmd_JogFwd      := HMI_Cmd_JogFwd,
    Cmd_JogRev      := HMI_Cmd_JogRev,
    Cmd_MoveRel     := HMI_Cmd_MoveRel,
    Cmd_MoveAbs     := HMI_Cmd_MoveAbs,
    Param_TargetPos := HMI_Param_TargetPos,
    Param_TargetVel := HMI_Param_TargetVel,
    Param_Accel     := HMI_Param_Accel,
    Param_Decel     := HMI_Param_Decel,
    Param_Jerk      := HMI_Param_Jerk,
    Act_Pos         => HMI_Act_Pos,
    Act_Vel         => HMI_Act_Vel,
    Act_Torque      => HMI_Act_Torque,
    Act_FollowErr   => HMI_Act_FollowErr,
    Sts_DrvReady    => HMI_Sts_DrvReady,
    Sts_DrvMainPwr  => HMI_Sts_DrvMainPwr,
    Sts_DrvPOT      => HMI_Sts_DrvPOT,
    Sts_DrvNOT      => HMI_Sts_DrvNOT,
    Sts_ServoOn     => HMI_Sts_ServoOn,
    Sts_Homed       => HMI_Sts_Homed,
    Sts_Busy        => HMI_Sts_Busy,
    Sts_AxisError   => HMI_Sts_AxisError,
    Sts_DriveFault  => HMI_Sts_DriveFault,
    Sts_ErrorID     => HMI_Sts_ErrorID,
    Sts_TravelBlocked => HMI_Sts_TravelBlocked,
    Sts_PwrBusy     => HMI_Sts_PwrBusy,
    Sts_PwrErr      => HMI_Sts_PwrErr,
    Sts_PwrErrID    => HMI_Sts_PwrErrID,
    Sts_HomeDone    => HMI_Sts_HomeDone,
    Sts_HomeBusy    => HMI_Sts_HomeBusy,
    Sts_HomeAborted => HMI_Sts_HomeAborted,
    Sts_HomeErr     => HMI_Sts_HomeErr,
    Sts_HomeErrID   => HMI_Sts_HomeErrID,
    Sts_MoveDone    => HMI_Sts_MoveDone,
    Sts_MoveBusy    => HMI_Sts_MoveBusy,
    Sts_MoveActive  => HMI_Sts_MoveActive,
    Sts_MoveAborted => HMI_Sts_MoveAborted,
    Sts_MoveErr     => HMI_Sts_MoveErr,
    Sts_MoveErrID   => HMI_Sts_MoveErrID
);

// ---------------------------------------------------------------------------
// 2. Axis 1 (MC_Axis001 -> HMI_Ax1_* globals)
// ---------------------------------------------------------------------------
fbAx1(
    Axis            := MC_Axis001,
    StationLock1    := HMI_Sts_Lock1,
    WdTrip          := wd_trip,
    EStop           := HMI_Sts_EStop,
    Cmd_ServoOn     := HMI_Ax1_Cmd_ServoOn,
    Cmd_Reset       := HMI_Ax1_Cmd_Reset,
    Cmd_Home        := HMI_Ax1_Cmd_Home,
    Cmd_Stop        := HMI_Ax1_Cmd_Stop,
    Cmd_JogFwd      := HMI_Ax1_Cmd_JogFwd,
    Cmd_JogRev      := HMI_Ax1_Cmd_JogRev,
    Cmd_MoveRel     := HMI_Ax1_Cmd_MoveRel,
    Cmd_MoveAbs     := HMI_Ax1_Cmd_MoveAbs,
    Param_TargetPos := HMI_Ax1_Param_TargetPos,
    Param_TargetVel := HMI_Ax1_Param_TargetVel,
    Param_Accel     := HMI_Ax1_Param_Accel,
    Param_Decel     := HMI_Ax1_Param_Decel,
    Param_Jerk      := HMI_Ax1_Param_Jerk,
    Act_Pos         => HMI_Ax1_Act_Pos,
    Act_Vel         => HMI_Ax1_Act_Vel,
    Act_Torque      => HMI_Ax1_Act_Torque,
    Act_FollowErr   => HMI_Ax1_Act_FollowErr,
    Sts_DrvReady    => HMI_Ax1_Sts_DrvReady,
    Sts_DrvMainPwr  => HMI_Ax1_Sts_DrvMainPwr,
    Sts_DrvPOT      => HMI_Ax1_Sts_DrvPOT,
    Sts_DrvNOT      => HMI_Ax1_Sts_DrvNOT,
    Sts_ServoOn     => HMI_Ax1_Sts_ServoOn,
    Sts_Homed       => HMI_Ax1_Sts_Homed,
    Sts_Busy        => HMI_Ax1_Sts_Busy,
    Sts_AxisError   => HMI_Ax1_Sts_AxisError,
    Sts_DriveFault  => HMI_Ax1_Sts_DriveFault,
    Sts_ErrorID     => HMI_Ax1_Sts_ErrorID,
    Sts_TravelBlocked => HMI_Ax1_Sts_TravelBlocked,
    Sts_PwrBusy     => HMI_Ax1_Sts_PwrBusy,
    Sts_PwrErr      => HMI_Ax1_Sts_PwrErr,
    Sts_PwrErrID    => HMI_Ax1_Sts_PwrErrID,
    Sts_HomeDone    => HMI_Ax1_Sts_HomeDone,
    Sts_HomeBusy    => HMI_Ax1_Sts_HomeBusy,
    Sts_HomeAborted => HMI_Ax1_Sts_HomeAborted,
    Sts_HomeErr     => HMI_Ax1_Sts_HomeErr,
    Sts_HomeErrID   => HMI_Ax1_Sts_HomeErrID,
    Sts_MoveDone    => HMI_Ax1_Sts_MoveDone,
    Sts_MoveBusy    => HMI_Ax1_Sts_MoveBusy,
    Sts_MoveActive  => HMI_Ax1_Sts_MoveActive,
    Sts_MoveAborted => HMI_Ax1_Sts_MoveAborted,
    Sts_MoveErr     => HMI_Ax1_Sts_MoveErr,
    Sts_MoveErrID   => HMI_Ax1_Sts_MoveErrID
);

// ---------------------------------------------------------------------------
// 3. Axis 2 (MC_Axis002 -> HMI_Ax2_* globals)
// ---------------------------------------------------------------------------
fbAx2(
    Axis            := MC_Axis002,
    StationLock1    := HMI_Sts_Lock1,
    WdTrip          := wd_trip,
    EStop           := HMI_Sts_EStop,
    Cmd_ServoOn     := HMI_Ax2_Cmd_ServoOn,
    Cmd_Reset       := HMI_Ax2_Cmd_Reset,
    Cmd_Home        := HMI_Ax2_Cmd_Home,
    Cmd_Stop        := HMI_Ax2_Cmd_Stop,
    Cmd_JogFwd      := HMI_Ax2_Cmd_JogFwd,
    Cmd_JogRev      := HMI_Ax2_Cmd_JogRev,
    Cmd_MoveRel     := HMI_Ax2_Cmd_MoveRel,
    Cmd_MoveAbs     := HMI_Ax2_Cmd_MoveAbs,
    Param_TargetPos := HMI_Ax2_Param_TargetPos,
    Param_TargetVel := HMI_Ax2_Param_TargetVel,
    Param_Accel     := HMI_Ax2_Param_Accel,
    Param_Decel     := HMI_Ax2_Param_Decel,
    Param_Jerk      := HMI_Ax2_Param_Jerk,
    Act_Pos         => HMI_Ax2_Act_Pos,
    Act_Vel         => HMI_Ax2_Act_Vel,
    Act_Torque      => HMI_Ax2_Act_Torque,
    Act_FollowErr   => HMI_Ax2_Act_FollowErr,
    Sts_DrvReady    => HMI_Ax2_Sts_DrvReady,
    Sts_DrvMainPwr  => HMI_Ax2_Sts_DrvMainPwr,
    Sts_DrvPOT      => HMI_Ax2_Sts_DrvPOT,
    Sts_DrvNOT      => HMI_Ax2_Sts_DrvNOT,
    Sts_ServoOn     => HMI_Ax2_Sts_ServoOn,
    Sts_Homed       => HMI_Ax2_Sts_Homed,
    Sts_Busy        => HMI_Ax2_Sts_Busy,
    Sts_AxisError   => HMI_Ax2_Sts_AxisError,
    Sts_DriveFault  => HMI_Ax2_Sts_DriveFault,
    Sts_ErrorID     => HMI_Ax2_Sts_ErrorID,
    Sts_TravelBlocked => HMI_Ax2_Sts_TravelBlocked,
    Sts_PwrBusy     => HMI_Ax2_Sts_PwrBusy,
    Sts_PwrErr      => HMI_Ax2_Sts_PwrErr,
    Sts_PwrErrID    => HMI_Ax2_Sts_PwrErrID,
    Sts_HomeDone    => HMI_Ax2_Sts_HomeDone,
    Sts_HomeBusy    => HMI_Ax2_Sts_HomeBusy,
    Sts_HomeAborted => HMI_Ax2_Sts_HomeAborted,
    Sts_HomeErr     => HMI_Ax2_Sts_HomeErr,
    Sts_HomeErrID   => HMI_Ax2_Sts_HomeErrID,
    Sts_MoveDone    => HMI_Ax2_Sts_MoveDone,
    Sts_MoveBusy    => HMI_Ax2_Sts_MoveBusy,
    Sts_MoveActive  => HMI_Ax2_Sts_MoveActive,
    Sts_MoveAborted => HMI_Ax2_Sts_MoveAborted,
    Sts_MoveErr     => HMI_Ax2_Sts_MoveErr,
    Sts_MoveErrID   => HMI_Ax2_Sts_MoveErrID
);
