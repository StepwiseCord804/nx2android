// Two common entries + a static stub table.
// 0) unimpl_stubs: named stubs for unimplemented imports, the k-th = movz x9,#k; b unimpl_entry (static code; iOS does not allow runtime generation)
// 1) unimpl_entry: stub entry for unimplemented imports, x9 = stub number; save x0-x8+lr and call unimpl_c(idx, regs).
// 2) dm_gate: the rewriter replaces svc / cntpct reads with "bl to this entry". On entry lr = the gate block return point (gate_dispatch uses it to look up which gate this is),
//    save x0-x30 to a contiguous area on the stack, call gate_dispatch(ret, regs), write back x0 (gate return value), return.
    .text
    .globl _unimpl_stubs
    .p2align 3
_unimpl_stubs:
    .set k, 0
    .rept 4096                // = hle.c MAX_STUB
    movz x9, #k
    b _unimpl_entry
    .set k, k + 1
    .endr

    .globl _unimpl_entry
    .p2align 2
_unimpl_entry:
    stp x29, x30, [sp, #-96]!
    mov x29, sp
    stp x0, x1, [sp, #16]
    stp x2, x3, [sp, #32]
    stp x4, x5, [sp, #48]
    stp x6, x7, [sp, #64]
    str x8, [sp, #80]
    mov x0, x9
    add x1, sp, #16
    bl _unimpl_c
    ldp x29, x30, [sp], #96
    ret

    .globl _dm_gate
    .p2align 4
_dm_gate:
#if defined(__ANDROID__)
    // A gate that stands for a counter read (mrs xN, cntpct_el0 / cntvct_el0; the games' clocks, profilers and timed spins) is answered here while the guest clock is the CPU's counter
    // (hle_os.c dm_gclk, dm.h: lag +0, hash +8, whole +16, frac +24, div625 +32, ss +40): six registers saved instead of all 66, no flag and no floating point state touched, no call.
    // Everything else goes on to 8: with the registers as they came: any other gate, a clock that is off, frozen or changing, and xN = x18, x29, x30, whose guest values are not
    // the registers here (gate_dispatch). The value is guest_ns() * 12 / 625 to the tick (clk_ns; x / 625 as a multiplication)
    stp x0, x1, [sp, #-48]!
    stp x2, x3, [sp, #16]
    stp x4, x5, [sp, #32]
    adrp x0, _dm_gclk@PAGE
    add x0, x0, _dm_gclk@PAGEOFF
    ldp x1, x2, [x0]                 // lag, hash
    tbnz x1, #63, 8f
    lsr x3, x30, #2                  // hle.c gate_h, then the open-addressing search of gate_dispatch up to an empty slot
    mul x3, x3, x2
    lsr x3, x3, #49
    adrp x2, _dm_gate_tab@PAGE
    add x2, x2, _dm_gate_tab@PAGEOFF
    add x3, x3, x3, lsl #1
    add x2, x2, x3, lsl #3
1:  ldr x3, [x2], #24
    cbz x3, 8f
    sub x3, x3, x30
    cbnz x3, 1b
    ldp w3, w5, [x2, #-16]           // kind, N
    sub w3, w3, #1
    lsr w3, w3, #1                   // 0 for G_CNTPCT (1) and G_CNTVCT (2) only
    cbnz w3, 8f
    ldr x4, [x0, #40]
    cbnz x4, 2f
    isb                              // the counter is read in program order, as clock_gettime reads it
    mrs x2, cntvct_el0
    b 3f
2:  mrs x2, S3_3_C14_C0_6            // cntvctss_el0 (FEAT_ECV): in program order by itself
3:  eor x3, x2, x2                   // the lag again, after the counter (an address that depends on the count): unchanged, or the clock was stopped or set going meanwhile
    ldr x3, [x0, x3]
    sub x3, x3, x1
    cbnz x3, 8f
    ldp x3, x4, [x0, #16]
    sub x2, x2, x1
    umulh x4, x2, x4
    madd x2, x2, x3, x4              // nanoseconds (clk_ns)
    ldr x3, [x0, #32]
    add x2, x2, x2, lsl #1
    lsl x2, x2, #2                   // * 12
    umulh x2, x2, x3
    lsr x2, x2, #7                   // / 625
    // xN = x2, the other five as they came. x0 (nn::os::GetSystemTick) first. A result in x0..x5 is not put through the saved copy: a pair load over the pair store and a newer single
    // one waits for both to reach the cache
    cbnz w5, 5f
    mov x0, x2
    ldr x1, [sp, #8]
4:  ldp x2, x3, [sp, #16]
    ldp x4, x5, [sp, #32]
    add sp, sp, #48
    ret
5:  adr x4, 6f
    add x4, x4, x5, lsl #3
    br x4
6:  b 8f                             // two instructions for each N
    nop
    mov x1, x2
    b 11f
    b 12f
    nop
    mov x3, x2
    b 13f
    mov x4, x2
    b 14f
    mov x5, x2
    b 15f
    .irp n, 6,7,8,9,10,11,12,13,14,15,16,17
    mov x\n, x2
    b 7f
    .endr
    b 8f                             // x18
    nop
    .irp n, 19,20,21,22,23,24,25,26,27,28
    mov x\n, x2
    b 7f
    .endr
    .rept 3                          // x29, x30, xzr
    b 8f
    nop
    .endr
7:  ldp x0, x1, [sp]
    b 4b
11: ldr x0, [sp]
    b 4b
12: ldr x3, [sp, #24]
    b 16f
13: ldr x2, [sp, #16]
16: ldp x0, x1, [sp]
    ldp x4, x5, [sp, #32]
    add sp, sp, #48
    ret
14: ldr x5, [sp, #40]
    b 17f
15: ldr x4, [sp, #32]
17: ldp x0, x1, [sp]
    ldp x2, x3, [sp, #16]
    add sp, sp, #48
    ret
8:  ldp x4, x5, [sp, #32]
    ldp x2, x3, [sp, #16]
    ldp x0, x1, [sp], #48
#endif
    // Open a 256-byte frame and save x0..x30 (x0..x29 in pairs, x30 alone); the gate may read and modify x0..x30
    sub sp, sp, #800
    stp x0, x1, [sp, #0]
    stp x2, x3, [sp, #16]
    stp x4, x5, [sp, #32]
    stp x6, x7, [sp, #48]
    stp x8, x9, [sp, #64]
    stp x10, x11, [sp, #80]
    stp x12, x13, [sp, #96]
    stp x14, x15, [sp, #112]
    stp x16, x17, [sp, #128]
    stp x18, x19, [sp, #144]
    stp x20, x21, [sp, #160]
    stp x22, x23, [sp, #176]
    stp x24, x25, [sp, #192]
    stp x26, x27, [sp, #208]
    stp x28, x29, [sp, #224]
    str x30, [sp, #240]
    stp q0, q1, [sp, #256]
    stp q2, q3, [sp, #288]
    stp q4, q5, [sp, #320]
    stp q6, q7, [sp, #352]
    stp q8, q9, [sp, #384]
    stp q10, q11, [sp, #416]
    stp q12, q13, [sp, #448]
    stp q14, q15, [sp, #480]
    stp q16, q17, [sp, #512]
    stp q18, q19, [sp, #544]
    stp q20, q21, [sp, #576]
    stp q22, q23, [sp, #608]
    stp q24, q25, [sp, #640]
    stp q26, q27, [sp, #672]
    stp q28, q29, [sp, #704]
    stp q30, q31, [sp, #736]
    mrs x9, nzcv
    str x9, [sp, #768]
    mrs x9, fpsr
    str x9, [sp, #776]
    mrs x9, fpcr
    str x9, [sp, #784]
    mov x0, x30              // Return point = gate identifier
    mov x1, sp               // regs
    bl _gate_dispatch
    ldr x9, [sp, #784]
    mrs x10, fpcr
    cmp x9, x10
    b.eq 9f
    msr fpcr, x9                     // only if the host changed it: a write can hold back every instruction after it until those before are done (the kernel's fpsimd_restore_fpcr skips it too)
9:
    ldr x9, [sp, #776]
    msr fpsr, x9
    ldr x9, [sp, #768]
    msr nzcv, x9
    ldp q0, q1, [sp, #256]
    ldp q2, q3, [sp, #288]
    ldp q4, q5, [sp, #320]
    ldp q6, q7, [sp, #352]
    ldp q8, q9, [sp, #384]
    ldp q10, q11, [sp, #416]
    ldp q12, q13, [sp, #448]
    ldp q14, q15, [sp, #480]
    ldp q16, q17, [sp, #512]
    ldp q18, q19, [sp, #544]
    ldp q20, q21, [sp, #576]
    ldp q22, q23, [sp, #608]
    ldp q24, q25, [sp, #640]
    ldp q26, q27, [sp, #672]
    ldp q28, q29, [sp, #704]
    ldp q30, q31, [sp, #736]
    // A gate may modify any general-purpose register: svc out-parameters are in x0..x8, and the target of mrs cntpct can be any xN (14 of the 33 sites in sdk are x19..x23)
    // ⇒ read back all of x0..x29 (x18 is the Apple platform register; the guest's x18 has been rewritten to the thread slot, so skip it and leave it alone)
    ldp x0, x1, [sp, #0]
    ldp x2, x3, [sp, #16]
    ldp x4, x5, [sp, #32]
    ldp x6, x7, [sp, #48]
    ldp x8, x9, [sp, #64]
    ldp x10, x11, [sp, #80]
    ldp x12, x13, [sp, #96]
    ldp x14, x15, [sp, #112]
    ldp x16, x17, [sp, #128]
    ldr x19, [sp, #152]
    ldp x20, x21, [sp, #160]
    ldp x22, x23, [sp, #176]
    ldp x24, x25, [sp, #192]
    ldp x26, x27, [sp, #208]
    ldp x28, x29, [sp, #224]
    ldr x30, [sp, #240]
    add sp, sp, #800
    ret

// 3) dm_thread_enter(entry, arg, sp): guest thread start. Switch to the guest stack given by the SDK and call entry with x0 = argument;
//    Horizon threads must exit via ExitThread; returning from entry is reported as an error.
    .globl _dm_thread_enter
    .p2align 2
_dm_thread_enter:
    mov sp, x2
    mov x29, #0
    mov x16, x0
    mov x0, x1
    adr x30, 1f
    br x16
1:  bl _dm_thread_returned
    brk #0
