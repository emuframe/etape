//*********************************************************************
//* ETAPESRV - ETAPE (Emuframe Tape Server) started task procedure
//*
//* Place in SYS1.PROCLIB or another PROCLIB in the JES2 concatenation
//* as member ETAPESRV.  HLQ.ETAPE.LOADLIB must be APF authorized.
//* ETAPECFG: server address and port, the unit ranges; the STC holds
//* it DISP=OLD, which also keeps a second ETAPESRV out: do not use
//* SHR nor add FREE=CLOSE.
//* HLQ: the installation's high-level qualifier (the installer's
//* default is SYS2): change it before use.
//*
//* Before S: OAM and DFRMM active, no ETAPE unit allocated to a job,
//* the tape server listening.  ETAPE varies its own units ONLINE at
//* ACTIVATE and OFFLINE at DEACTIVATE: never VARY one by hand while
//* ETAPESRV is active.
//*
//* S ETAPESRV                  start (inactive), ETAP005I when ready
//* S ETAPESRV,DEBUG=YES        the same, with the detail messages of
//*                             START, ACTIVATE and the jobs (ETAP009I)
//* S ETAPESRV,AUTOACT=YES      the same, and it gives its own
//*                             ACTIVATE (ETAP764I).  With no server it
//*                             tries every 30 seconds (ETAP765W).  For
//*                             every start: AUTOACT=YES in the PROC
//*                             statement, and S ETAPESRV,AUTOACT=NO
//*                             for one start without it
//* F ETAPESRV,ACTIVATE         units, hooks and the server (ETAP010I)
//* F ETAPESRV,STATUS           summary; STATUS,DETAIL or ,UNIT=dddd
//* F ETAPESRV,DEACTIVATE       units offline, hooks out (ETAP011I)
//* F ETAPESRV,RECOVER,UNIT=dddd  one unit's recovery
//* P ETAPESRV                  stop (deactivates first)
//*
//* TIME=NOLIMIT: the STC is a dubbed UNIX process whose
//* CPU limit is the JCL's TIME= or JES2's STC class time; without it
//* a limited STC class ends ETAPESRV SEC6 FD1D (SIGXCPU) under load.
//* (IBM z/OS 3.1 MVS JCL Reference, chapter 7, started tasks.)
//*********************************************************************
//ETAPESRV PROC DEBUG=NO,AUTOACT=NO
//ETAPESRV EXEC PGM=ETAPESRV,REGION=0M,TIME=NOLIMIT,
//   PARM='DEBUG=&DEBUG,AUTOACT=&AUTOACT'
//STEPLIB  DD DSN=HLQ.ETAPE.LOADLIB,DISP=SHR
//ETAPECFG DD DSN=HLQ.ETAPE.CONFIG(ETAPECFG),DISP=OLD
//SYSPRINT DD SYSOUT=*
