"""
The engineering function library.

Every entry declares three things: how many arguments it takes, what the
dimensions of those arguments must be (and what dimension comes out), and the
numeric implementation.  The dimension rule runs before any arithmetic, so
`buck_ripple_i(12 V, 3.3 V, 10 uH, 500 kHz)` is checked for sanity and
`buck_ripple_i(12 V, 3.3 V, 10 uF, 500 kHz)` is rejected with a message that
names the offending argument.

Formulae here are standard engineering approximations.  Where a model is
empirical (MLCC DC-bias, IPC-2221 trace width, microstrip impedance) the
docstring says so.  They are decision aids, not a substitute for vendor data.
"""

import math
from . import units as U
from .units import DimensionError

STR = "STR"

# ---------------------------------------------------------------- constants
PI = math.pi
Q_E = 1.602176634e-19          # elementary charge, C
K_B = 1.380649e-23             # Boltzmann, J/K
C0 = 299792458.0               # speed of light, m/s
EPS0 = 8.8541878128e-12        # F/m
MU0 = 1.25663706212e-6         # H/m
H_P = 6.62607015e-34           # J*s
Z0_FREE = 376.730313668        # ohm
T290 = 290.0                   # K, reference noise temperature
RHO_CU = 1.72e-8               # ohm*m at 20 degC
ALPHA_CU = 0.00393             # 1/K

CONSTANTS = {
    "pi":    (PI, U.DIMLESS, None),
    "e":     (math.e, U.DIMLESS, None),
    "q":     (Q_E, U.D_CHARGE, "C"),
    "k_B":   (K_B, U.dim_div(U.D_ENERGY, U.D_TEMP), "J/K"),
    "c0":    (C0, U.D_VELOCITY, "m/s"),
    "eps0":  (EPS0, U.dim_div(U.D_CAPACITANCE, U.D_LENGTH), "F/m"),
    "mu0":   (MU0, U.dim_div(U.D_INDUCTANCE, U.D_LENGTH), "H/m"),
    "h_p":   (H_P, U.dim_mul(U.D_ENERGY, U.D_TIME), "J*s"),
    "Z0":    (Z0_FREE, U.D_RESISTANCE, "ohm"),
    "T290":  (T290, U.D_TEMP, "K"),
    "rho_cu": (RHO_CU, U.dim_mul(U.D_RESISTANCE, U.D_LENGTH), "ohm*m"),
    "inf":   (float("inf"), U.DIMLESS, None),
}

# ------------------------------------------------------------ dim helpers
D = U._d
D_PER_LEN = U.dim_div(U.DIMLESS, U.D_LENGTH)
D_THERMAL_RES = U.D_THERMAL_RES
D_NOISE_V = U.dim_mul(U.D_VOLTAGE, D(s="1/2"))       # V/sqrt(Hz)
D_NOISE_I = U.dim_mul(U.D_CURRENT, D(s="1/2"))
D_TIME_PER_LEN = U.dim_div(U.D_TIME, U.D_LENGTH)


def _nm(fname, i):
    return "argument %d of %s()" % (i + 1, fname)


def need(fname, dims, i, expect, what):
    if dims[i] is STR:
        raise DimensionError("%s must be a %s, got a string" % (_nm(fname, i), what))
    if dims[i] != expect:
        raise DimensionError(
            "%s must be %s [%s], got [%s]"
            % (_nm(fname, i), what, U.dim_str(expect), U.dim_str(dims[i])))


def need_str(fname, dims, i):
    if dims[i] is not STR:
        raise DimensionError("%s must be a quoted string" % _nm(fname, i))


def need_dimless(fname, dims, i):
    need(fname, dims, i, U.DIMLESS, "dimensionless")


def need_same(fname, dims, i, j):
    if dims[i] is STR or dims[j] is STR:
        raise DimensionError("%s and %s must be quantities" % (_nm(fname, i), _nm(fname, j)))
    if dims[i] != dims[j]:
        raise DimensionError(
            "%s [%s] and %s [%s] must have the same dimension"
            % (_nm(fname, i), U.dim_str(dims[i]), _nm(fname, j), U.dim_str(dims[j])))


REGISTRY = {}


def reg(name, arity, dimrule, fn, sig, doc, cat, validity=None):
    lo, hi = arity if isinstance(arity, tuple) else (arity, arity)
    REGISTRY[name] = {
        "name": name, "min": lo, "max": hi, "dims": dimrule, "fn": fn,
        "sig": sig, "doc": doc, "cat": cat, "validity": validity,
    }


def simple(spec, out, name):
    """Build a dim rule from a list of expected dims (None = any).

    Only the arguments actually supplied are checked, so functions with
    optional trailing arguments (efficiency, quiescent current, ambient) do
    not fault when the caller omits them.
    """
    def rule(dims):
        for i, want in enumerate(spec[:len(dims)]):
            if want is None:
                continue
            if want is STR:
                need_str(name, dims, i)
            else:
                need(name, dims, i, want, U.dim_str(want))
        return out(dims) if callable(out) else out
    return rule


V, A, R, F_, H_, W_, S_, HZ, K_, M_, J_, C_ = (
    U.D_VOLTAGE, U.D_CURRENT, U.D_RESISTANCE, U.D_CAPACITANCE, U.D_INDUCTANCE,
    U.D_POWER, U.D_TIME, U.D_FREQ, U.D_TEMP, U.D_LENGTH, U.D_ENERGY, U.D_CHARGE)
DL = U.DIMLESS


# ============================================================== math core
def _rule_same_all(name, out_idx=0):
    def rule(dims):
        for i in range(1, len(dims)):
            need_same(name, dims, 0, i)
        return dims[out_idx]
    return rule


def _rule_all_dimless(name):
    def rule(dims):
        for i in range(len(dims)):
            need_dimless(name, dims, i)
        return DL
    return rule


for _n, _f in (("exp", math.exp), ("ln", math.log), ("log10", math.log10),
               ("log2", math.log2), ("sin", math.sin), ("cos", math.cos),
               ("tan", math.tan), ("asin", math.asin), ("acos", math.acos),
               ("atan", math.atan), ("sinh", math.sinh), ("cosh", math.cosh),
               ("tanh", math.tanh)):
    reg(_n, 1, _rule_all_dimless(_n), _f, "%s(x)" % _n,
        "Dimensionless %s." % _n, "math")

reg("sqrt", 1, lambda d: (need_str_no("sqrt", d), U.dim_pow(d[0], 0.5))[1],
    math.sqrt, "sqrt(x)", "Square root; halves every dimension exponent.", "math")


def need_str_no(name, dims):
    for i, d in enumerate(dims):
        if d is STR:
            raise DimensionError("%s cannot take a string" % _nm(name, i))


reg("abs", 1, lambda d: (need_str_no("abs", d), d[0])[1], abs, "abs(x)",
    "Absolute value, dimension preserved.", "math")
reg("sign", 1, lambda d: (need_str_no("sign", d), DL)[1],
    lambda x: (x > 0) - (x < 0), "sign(x)", "-1, 0 or +1.", "math")
reg("min", (2, 8), _rule_same_all("min"), min, "min(a, b, ...)",
    "Smallest of the arguments; all must share a dimension.", "math")
reg("max", (2, 8), _rule_same_all("max"), max, "max(a, b, ...)",
    "Largest of the arguments; all must share a dimension.", "math")
reg("hypot", 2, _rule_same_all("hypot"), math.hypot, "hypot(a, b)",
    "sqrt(a^2 + b^2), the RSS of two same-dimension quantities.", "math")
reg("clamp", 3, _rule_same_all("clamp"),
    lambda x, lo, hi: lo if x < lo else (hi if x > hi else x),
    "clamp(x, lo, hi)", "Constrain x to [lo, hi].", "math")
reg("atan2", 2, _rule_same_all("atan2", 0) and (lambda d: (need_same("atan2", d, 0, 1), DL)[1]),
    math.atan2, "atan2(y, x)", "Four-quadrant arctangent, result in radians.", "math")
reg("floor", 1, _rule_all_dimless("floor"), math.floor, "floor(x)", "Round down.", "math")
reg("ceil", 1, _rule_all_dimless("ceil"), math.ceil, "ceil(x)", "Round up.", "math")


# ========================================================= analog / power
def _f_divider(v, r1, r2):
    return v * r2 / (r1 + r2)


reg("divider", 3, lambda d: (need_same("divider", d, 1, 2), d[0])[1], _f_divider,
    "divider(v_in, r_top, r_bottom)",
    "Unloaded resistive divider output. Works for any input dimension.", "analog")

reg("parallel", (2, 6),
    _rule_same_all("parallel"),
    lambda *xs: 1.0 / sum(1.0 / x for x in xs),
    "parallel(a, b, ...)",
    "Reciprocal-sum combination: resistors in parallel, capacitors in series.", "analog")

reg("power_v", 2, simple([V, R], W_, "power_v"), lambda v, r: v * v / r,
    "power_v(v, r)", "Resistive dissipation from voltage across it, V^2/R.", "analog")
reg("power_i", 2, simple([A, R], W_, "power_i"), lambda i, r: i * i * r,
    "power_i(i, r)", "Resistive dissipation from current through it, I^2*R.", "analog")

reg("thermal_noise_v", 3, simple([R, HZ, K_], V, "thermal_noise_v"),
    lambda r, bw, t: math.sqrt(4.0 * K_B * t * r * bw),
    "thermal_noise_v(r, bandwidth, temperature)",
    "Johnson-Nyquist noise voltage, sqrt(4kTRB), RMS.", "analog")
reg("thermal_noise_density", 2, simple([R, K_], D_NOISE_V, "thermal_noise_density"),
    lambda r, t: math.sqrt(4.0 * K_B * t * r),
    "thermal_noise_density(r, temperature)",
    "Johnson noise spectral density in V/sqrt(Hz).", "analog")
reg("shot_noise_i", 2, simple([A, HZ], A, "shot_noise_i"),
    lambda i, bw: math.sqrt(2.0 * Q_E * i * bw),
    "shot_noise_i(current, bandwidth)", "Shot noise current, sqrt(2qIB), RMS.", "analog")

reg("junction_temp", 3, simple([W_, D_THERMAL_RES, K_], K_, "junction_temp"),
    lambda p, rth, ta: ta + p * rth,
    "junction_temp(power, rth_ja, ambient)",
    "Steady-state junction temperature. Convert the result with -> degC.", "analog")
reg("rth_required", 3, simple([W_, K_, K_], D_THERMAL_RES, "rth_required"),
    lambda p, tjmax, ta: (tjmax - ta) / p,
    "rth_required(power, tj_max, ambient)",
    "Maximum thermal resistance that keeps the junction under tj_max.", "analog")

reg("ldo_power", (3, 4), simple([V, V, A, A], W_, "ldo_power"),
    lambda vin, vout, iout, iq=0.0: (vin - vout) * iout + vin * iq,
    "ldo_power(v_in, v_out, i_out [, i_q])",
    "Dissipation in a linear regulator including quiescent current.", "analog")
reg("ldo_efficiency", 2, simple([V, V], DL, "ldo_efficiency"),
    lambda vin, vout: vout / vin,
    "ldo_efficiency(v_in, v_out)", "Best-case LDO efficiency, Vout/Vin.", "analog")

reg("buck_duty", (2, 3), simple([V, V, DL], DL, "buck_duty"),
    lambda vin, vout, eff=1.0: vout / (vin * eff),
    "buck_duty(v_in, v_out [, efficiency])", "Buck converter duty cycle in CCM.", "analog")
reg("boost_duty", (2, 3), simple([V, V, DL], DL, "boost_duty"),
    lambda vin, vout, eff=1.0: 1.0 - (vin * eff) / vout,
    "boost_duty(v_in, v_out [, efficiency])", "Boost converter duty cycle in CCM.", "analog")
reg("buck_ripple_i", 4, simple([V, V, H_, HZ], A, "buck_ripple_i"),
    lambda vin, vout, l, f: vout * (vin - vout) / (vin * l * f),
    "buck_ripple_i(v_in, v_out, l, f_sw)",
    "Peak-to-peak inductor ripple current in a CCM buck.", "analog")
reg("buck_ripple_v", (3, 4), simple([A, F_, HZ, R], V, "buck_ripple_v"),
    lambda dil, c, f, esr=0.0: dil / (8.0 * c * f) + dil * esr,
    "buck_ripple_v(delta_i_l, c_out, f_sw [, esr])",
    "Output ripple voltage: capacitive term plus ESR term.", "analog")
reg("inductor_energy", 2, simple([H_, A], J_, "inductor_energy"),
    lambda l, i: 0.5 * l * i * i, "inductor_energy(l, i)",
    "Energy stored in an inductor, used for saturation and snubber sizing.", "analog")
reg("cap_energy", 2, simple([F_, V], J_, "cap_energy"),
    lambda c, v: 0.5 * c * v * v, "cap_energy(c, v)", "Energy stored in a capacitor.", "analog")
reg("cap_droop", 3, simple([A, S_, F_], V, "cap_droop"),
    lambda i, dt, c: i * dt / c, "cap_droop(i, dt, c)",
    "Voltage sag when a capacitor supplies i for dt. The decoupling equation.", "analog")
reg("cap_charge_time", 3, simple([F_, V, A], S_, "cap_charge_time"),
    lambda c, dv, i: c * dv / i, "cap_charge_time(c, dv, i)",
    "Time for a constant current to move a capacitor by dv.", "analog")
reg("rc_tau", 2, simple([R, F_], S_, "rc_tau"), lambda r, c: r * c,
    "rc_tau(r, c)", "RC time constant.", "analog")
reg("rc_rise_1090", 2, simple([R, F_], S_, "rc_rise_1090"), lambda r, c: 2.1972 * r * c,
    "rc_rise_1090(r, c)", "10%-90% rise time of an RC network, ln(9)*RC.", "analog")
reg("rl_tau", 2, simple([H_, R], S_, "rl_tau"), lambda l, r: l / r,
    "rl_tau(l, r)", "RL time constant.", "analog")
reg("lc_resonance", 2, simple([H_, F_], HZ, "lc_resonance"),
    lambda l, c: 1.0 / (2.0 * PI * math.sqrt(l * c)),
    "lc_resonance(l, c)", "LC resonant frequency.", "analog")
reg("esr_loss", 2, simple([A, R], W_, "esr_loss"), lambda i, esr: i * i * esr,
    "esr_loss(i_rms, esr)", "Capacitor self-heating from ripple current.", "analog")

reg("adc_lsb", 2, simple([V, DL], V, "adc_lsb"), lambda vref, bits: vref / (2.0 ** bits),
    "adc_lsb(v_ref, bits)", "One least-significant bit of an ADC or DAC.", "analog")
reg("adc_snr_ideal", 1, simple([DL], DL, "adc_snr_ideal"), lambda bits: 6.02 * bits + 1.76,
    "adc_snr_ideal(bits)", "Ideal quantisation SNR in dB, 6.02N + 1.76.", "analog")
reg("enob", 1, simple([DL], DL, "enob"), lambda snr_db: (snr_db - 1.76) / 6.02,
    "enob(snr_db)", "Effective number of bits implied by a measured SNR.", "analog")
reg("rms_sine", 1, lambda d: (need_str_no("rms_sine", d), d[0])[1],
    lambda pp: pp / (2.0 * math.sqrt(2.0)),
    "rms_sine(peak_to_peak)", "RMS value of a sine given its peak-to-peak amplitude.", "analog")
reg("pp_sine", 1, lambda d: (need_str_no("pp_sine", d), d[0])[1],
    lambda rms: rms * 2.0 * math.sqrt(2.0),
    "pp_sine(rms)", "Peak-to-peak of a sine given its RMS value.", "analog")
reg("battery_life", 2, simple([C_, A], S_, "battery_life"), lambda cap, i: cap / i,
    "battery_life(capacity, i_avg)",
    "Runtime from a charge capacity (use Ah or mAh) and average draw.", "analog")

reg("wire_res", 3, simple([U.dim_mul(R, M_), M_, U.D_AREA], R, "wire_res"),
    lambda rho, length, area: rho * length / area,
    "wire_res(rho, length, area)", "Conductor resistance, rho*L/A.", "analog")
reg("cu_res", (3, 4), simple([M_, M_, M_, K_], R, "cu_res"),
    lambda length, width, thick, temp=293.15:
        RHO_CU * (1.0 + ALPHA_CU * (temp - 293.15)) * length / (width * thick),
    "cu_res(length, width, thickness [, temperature])",
    "Copper trace resistance with temperature coefficient applied.", "analog")


def _ipc2221_width(current, delta_t, thickness_m, external=1.0):
    """IPC-2221 empirical trace width.  Returns width in metres.

    A[mils^2] = (I / (k * dT^0.44)) ^ (1/0.725), k = 0.048 external, 0.024 internal.
    Valid roughly for I < 35 A, dT < 100 K, width < 400 mil.  An estimate only.
    """
    k = 0.048 if external >= 0.5 else 0.024
    area_mil2 = (current / (k * (delta_t ** 0.44))) ** (1.0 / 0.725)
    thickness_mil = thickness_m / 2.54e-5
    return (area_mil2 / thickness_mil) * 2.54e-5


reg("ipc2221_width", (3, 4), simple([A, K_, M_, DL], M_, "ipc2221_width"),
    _ipc2221_width,
    "ipc2221_width(current, delta_t, cu_thickness [, external])",
    "IPC-2221 trace width estimate. external=1 for outer layers, 0 for inner. "
    "Empirical curve fit, not a thermal simulation.", "analog")


def _mlcc_retention(v_dc, v_rated, dielectric, case):
    """First-order MLCC DC-bias capacitance retention (0..1).

    Class 1 (C0G/NP0) has no bias sensitivity.  Class 2 (X7R/X5R/Y5V) loses
    capacitance roughly as a power law in Vdc/Vrated, more severely in smaller
    packages.  ALWAYS confirm against the vendor's bias curve before relying
    on the number - this is a screening estimate that exists so the loss is
    not silently zero in your maths.
    """
    d = str(dielectric).upper().replace("-", "").replace(" ", "")
    if d in ("C0G", "NP0", "COG", "CLASS1"):
        return 1.0
    k_case = {"0201": 0.86, "0402": 0.78, "0603": 0.68, "0805": 0.58,
              "1206": 0.48, "1210": 0.42, "1812": 0.38, "2220": 0.34}
    k = k_case.get(str(case).strip(), 0.68)
    if d.startswith("Y5V") or d.startswith("Z5U"):
        k = min(0.95, k + 0.15)
    elif d.startswith("X5R"):
        k = min(0.95, k + 0.05)
    x = 0.0 if v_rated <= 0 else max(0.0, min(1.6, v_dc / v_rated))
    return max(0.05, 1.0 - k * (x ** 0.9))


reg("mlcc_retention", 4, simple([V, V, STR, STR], DL, "mlcc_retention"),
    _mlcc_retention,
    'mlcc_retention(v_dc, v_rated, "X7R", "0603")',
    "Fraction of nameplate capacitance surviving DC bias. Empirical screening "
    "model - confirm against the vendor bias curve.", "analog")
reg("mlcc_cap", 5, simple([F_, V, V, STR, STR], F_, "mlcc_cap"),
    lambda c, vdc, vrated, diel, case: c * _mlcc_retention(vdc, vrated, diel, case),
    'mlcc_cap(c_nom, v_dc, v_rated, "X7R", "0603")',
    "Effective capacitance after DC-bias derating. The single most common "
    "silent margin killer in modern designs.", "analog")


# ============================================================== digital
reg("i2c_rp_min", 3, simple([V, V, A], R, "i2c_rp_min"),
    lambda vdd, vol, iol: (vdd - vol) / iol,
    "i2c_rp_min(v_dd, v_ol_max, i_ol)",
    "Smallest legal I2C pull-up: the bus device must still pull below VOL.", "digital")
reg("i2c_rp_max", 2, simple([S_, F_], R, "i2c_rp_max"),
    lambda tr, cb: tr / (0.8473 * cb),
    "i2c_rp_max(t_rise_max, c_bus)",
    "Largest pull-up that still meets the rise-time spec for a given bus capacitance.", "digital")
reg("pullup_current", 3, simple([V, V, R], A, "pullup_current"),
    lambda vdd, vol, r: (vdd - vol) / r,
    "pullup_current(v_dd, v_ol, r_pullup)", "Sink current demanded by a pull-up.", "digital")
reg("logic_margin_high", 2, simple([V, V], V, "logic_margin_high"),
    lambda voh, vih: voh - vih,
    "logic_margin_high(v_oh_min, v_ih_min)",
    "High-level noise margin. Negative means the interface does not work.", "digital")
reg("logic_margin_low", 2, simple([V, V], V, "logic_margin_low"),
    lambda vil, vol: vil - vol,
    "logic_margin_low(v_il_max, v_ol_max)", "Low-level noise margin.", "digital")
reg("xtal_cext", 2, simple([F_, F_], F_, "xtal_cext"),
    lambda cl, cstray: 2.0 * (cl - cstray),
    "xtal_cext(c_load, c_stray)",
    "External load capacitors for a parallel-resonant crystal, 2*(CL - Cstray).", "digital")
reg("setup_slack", 5, simple([S_, S_, S_, S_, S_], S_, "setup_slack"),
    lambda tclk, tco, tpd, tsu, tskew: tclk - tco - tpd - tsu + tskew,
    "setup_slack(t_clk, t_co, t_pd, t_su, t_skew)",
    "Setup timing slack. Negative slack is a failing path.", "digital")
reg("hold_slack", 4, simple([S_, S_, S_, S_], S_, "hold_slack"),
    lambda tco, tpd, thold, tskew: tco + tpd - thold - tskew,
    "hold_slack(t_co, t_pd, t_hold, t_skew)", "Hold timing slack.", "digital")
reg("dyn_power", 3, simple([F_, V, HZ], W_, "dyn_power"),
    lambda c, v, f: c * v * v * f,
    "dyn_power(c_load, v_swing, f)", "CMOS dynamic switching power, C*V^2*f.", "digital")
reg("charge_per_edge", 2, simple([F_, V], C_, "charge_per_edge"),
    lambda c, v: c * v, "charge_per_edge(c, v)",
    "Charge moved per switching edge; multiply by rate for average current.", "digital")
reg("rise_time_bw", 1, simple([HZ], S_, "rise_time_bw"), lambda bw: 0.35 / bw,
    "rise_time_bw(bandwidth)", "10-90% rise time implied by a bandwidth, 0.35/BW.", "digital")
reg("bw_from_rise", 1, simple([S_], HZ, "bw_from_rise"), lambda tr: 0.35 / tr,
    "bw_from_rise(t_rise)", "Bandwidth implied by an edge rate.", "digital")
reg("knee_freq", 1, simple([S_], HZ, "knee_freq"), lambda tr: 0.5 / tr,
    "knee_freq(t_rise)",
    "Johnson's knee frequency, 0.5/tr - above this, layout starts to matter.", "digital")
reg("ppm_error", 2, simple([DL, HZ], HZ, "ppm_error"), lambda ppm, f: ppm * 1e-6 * f,
    "ppm_error(ppm, f_nominal)", "Absolute frequency error from a ppm spec.", "digital")
reg("baud_error", 3, simple([HZ, DL, HZ], DL, "baud_error"),
    lambda fclk, div, baud: (fclk / div) / baud - 1.0,
    "baud_error(f_clk, divisor, baud_target)",
    "Fractional UART baud rate error. Keep the magnitude under about 2%.", "digital")


# ================================================================== RF / SI
reg("w_to_dbm", 1, simple([W_], DL, "w_to_dbm"), lambda p: 10.0 * math.log10(p / 1e-3),
    "w_to_dbm(power)", "Convert power to dBm.", "rf")
reg("dbm_to_w", 1, simple([DL], W_, "dbm_to_w"), lambda x: 1e-3 * 10.0 ** (x / 10.0),
    "dbm_to_w(dbm)", "Convert dBm to watts.", "rf")
reg("db", 1, simple([DL], DL, "db"), lambda r: 10.0 * math.log10(r),
    "db(power_ratio)", "Power ratio to dB.", "rf")
reg("db20", 1, simple([DL], DL, "db20"), lambda r: 20.0 * math.log10(r),
    "db20(amplitude_ratio)", "Amplitude ratio to dB.", "rf")
reg("undb", 1, simple([DL], DL, "undb"), lambda x: 10.0 ** (x / 10.0),
    "undb(db)", "dB to power ratio.", "rf")
reg("undb20", 1, simple([DL], DL, "undb20"), lambda x: 10.0 ** (x / 20.0),
    "undb20(db)", "dB to amplitude ratio.", "rf")
reg("wavelength", (1, 2), simple([HZ, DL], M_, "wavelength"),
    lambda f, er=1.0: C0 / (f * math.sqrt(er)),
    "wavelength(f [, er])", "Free-space or in-medium wavelength.", "rf")
reg("fspl_db", 2, simple([M_, HZ], DL, "fspl_db"),
    lambda d, f: 20.0 * math.log10(4.0 * PI * d * f / C0),
    "fspl_db(distance, frequency)", "Free-space path loss in dB.", "rf")
reg("noise_floor_dbm", 2, simple([HZ, K_], DL, "noise_floor_dbm"),
    lambda bw, t=T290: 10.0 * math.log10(K_B * t * bw / 1e-3),
    "noise_floor_dbm(bandwidth, temperature)",
    "Thermal noise floor; about -174 dBm/Hz at 290 K.", "rf")
reg("friis_nf2", 3, simple([DL, DL, DL], DL, "friis_nf2"),
    lambda nf1, g1, nf2: 10.0 * math.log10(
        10 ** (nf1 / 10.0) + (10 ** (nf2 / 10.0) - 1.0) / 10 ** (g1 / 10.0)),
    "friis_nf2(nf1_db, gain1_db, nf2_db)",
    "Cascaded noise figure of two stages (Friis).", "rf")
reg("friis_nf3", 5, simple([DL, DL, DL, DL, DL], DL, "friis_nf3"),
    lambda nf1, g1, nf2, g2, nf3: 10.0 * math.log10(
        10 ** (nf1 / 10.0)
        + (10 ** (nf2 / 10.0) - 1.0) / 10 ** (g1 / 10.0)
        + (10 ** (nf3 / 10.0) - 1.0) / 10 ** ((g1 + g2) / 10.0)),
    "friis_nf3(nf1, g1, nf2, g2, nf3)  [all dB]",
    "Cascaded noise figure of three stages (Friis).", "rf")
reg("skin_depth", (2, 3), simple([HZ, U.dim_mul(R, M_), DL], M_, "skin_depth"),
    lambda f, rho, mur=1.0: math.sqrt(rho / (PI * f * MU0 * mur)),
    "skin_depth(f, rho [, mu_r])", "Skin depth in a conductor.", "rf")
reg("gamma_from_z", 2, simple([R, R], DL, "gamma_from_z"),
    lambda zl, z0: abs((zl - z0) / (zl + z0)),
    "gamma_from_z(z_load, z_0)", "Magnitude of the reflection coefficient.", "rf")
reg("vswr_from_gamma", 1, simple([DL], DL, "vswr_from_gamma"),
    lambda g: (1.0 + abs(g)) / (1.0 - abs(g)),
    "vswr_from_gamma(gamma)", "VSWR from reflection coefficient magnitude.", "rf")
reg("gamma_from_vswr", 1, simple([DL], DL, "gamma_from_vswr"),
    lambda v: (v - 1.0) / (v + 1.0), "gamma_from_vswr(vswr)", "Reflection coefficient.", "rf")
reg("return_loss_db", 1, simple([DL], DL, "return_loss_db"),
    lambda g: -20.0 * math.log10(abs(g)), "return_loss_db(gamma)", "Return loss in dB.", "rf")
reg("q_factor", 2, simple([HZ, HZ], DL, "q_factor"), lambda f0, bw: f0 / bw,
    "q_factor(f_0, bandwidth)", "Loaded Q of a resonator.", "rf")


def _microstrip_eeff(w, h, er):
    u = w / h
    return (er + 1.0) / 2.0 + (er - 1.0) / 2.0 * (1.0 / math.sqrt(1.0 + 12.0 / u))


def _microstrip_z0(w, h, er):
    """Hammerstad microstrip characteristic impedance, zero-thickness form."""
    u = w / h
    ee = _microstrip_eeff(w, h, er)
    if u <= 1.0:
        return (60.0 / math.sqrt(ee)) * math.log(8.0 / u + u / 4.0)
    return (120.0 * PI / math.sqrt(ee)) / (u + 1.393 + 0.667 * math.log(u + 1.444))


reg("microstrip_eeff", 3, simple([M_, M_, DL], DL, "microstrip_eeff"),
    _microstrip_eeff, "microstrip_eeff(width, height, er)",
    "Effective permittivity of a microstrip (Hammerstad).", "rf")
reg("microstrip_z0", 3, simple([M_, M_, DL], R, "microstrip_z0"),
    _microstrip_z0, "microstrip_z0(width, height, er)",
    "Microstrip characteristic impedance (Hammerstad, t=0). Approximation - "
    "verify with a field solver for controlled impedance.", "rf")


def _stripline_z0(w, b, t, er):
    we = w + (t / PI) * (1.0 - 0.5 * math.log((t / (2 * b - t)) ** 2 +
                                              (0.0796 * t / (w + 1.1 * t)) ** 2))
    return (60.0 / math.sqrt(er)) * math.log(4.0 * b / (0.67 * PI * (0.8 * we + t)))


reg("stripline_z0", 4, simple([M_, M_, M_, DL], R, "stripline_z0"),
    _stripline_z0, "stripline_z0(width, plate_spacing, thickness, er)",
    "Symmetric stripline impedance (IPC-2141 form). Approximation.", "rf")
reg("prop_delay", 1, simple([DL], D_TIME_PER_LEN, "prop_delay"),
    lambda ee: math.sqrt(ee) / C0, "prop_delay(er_eff)",
    "Propagation delay per unit length on a transmission line.", "rf")
reg("critical_length", 2, simple([S_, DL], M_, "critical_length"),
    lambda tr, ee: tr * C0 / (math.sqrt(ee) * 6.0),
    "critical_length(t_rise, er_eff)",
    "Trace length beyond which a net should be treated as a transmission line "
    "(one sixth of the electrical rise length).", "rf")

NUMFUNCS = {k: v["fn"] for k, v in REGISTRY.items()}


def catalog():
    out = {}
    for name, e in sorted(REGISTRY.items()):
        out.setdefault(e["cat"], []).append(
            {"name": name, "sig": e["sig"], "doc": e["doc"],
             "validity": bool(e.get("validity"))})
    return out


# ============================================================ E-series
# IEC 60063 preferred number series.  E48/E96/E192 are computed from the
# canonical published tables, not the naive 10^(k/n) formula, because the
# standard rounds several values irregularly (e.g. 8.2 in E24, 9.19 in E96).

E3 = [1.0, 2.2, 4.7]
E6 = [1.0, 1.5, 2.2, 3.3, 4.7, 6.8]
E12 = [1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2]
E24 = [1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0,
       3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1]
E48 = [1.00, 1.05, 1.10, 1.15, 1.21, 1.27, 1.33, 1.40, 1.47, 1.54, 1.62, 1.69,
       1.78, 1.87, 1.96, 2.05, 2.15, 2.26, 2.37, 2.49, 2.61, 2.74, 2.87, 3.01,
       3.16, 3.32, 3.48, 3.65, 3.83, 4.02, 4.22, 4.42, 4.64, 4.87, 5.11, 5.36,
       5.62, 5.90, 6.19, 6.49, 6.81, 7.15, 7.50, 7.87, 8.25, 8.66, 9.09, 9.53]
E96 = [1.00, 1.02, 1.05, 1.07, 1.10, 1.13, 1.15, 1.18, 1.21, 1.24, 1.27, 1.30,
       1.33, 1.37, 1.40, 1.43, 1.47, 1.50, 1.54, 1.58, 1.62, 1.65, 1.69, 1.74,
       1.78, 1.82, 1.87, 1.91, 1.96, 2.00, 2.05, 2.10, 2.15, 2.21, 2.26, 2.32,
       2.37, 2.43, 2.49, 2.55, 2.61, 2.67, 2.74, 2.80, 2.87, 2.94, 3.01, 3.09,
       3.16, 3.24, 3.32, 3.40, 3.48, 3.57, 3.65, 3.74, 3.83, 3.92, 4.02, 4.12,
       4.22, 4.32, 4.42, 4.53, 4.64, 4.75, 4.87, 4.99, 5.11, 5.23, 5.36, 5.49,
       5.62, 5.76, 5.90, 6.04, 6.19, 6.34, 6.49, 6.65, 6.81, 6.98, 7.15, 7.32,
       7.50, 7.68, 7.87, 8.06, 8.25, 8.45, 8.66, 8.87, 9.09, 9.31, 9.53, 9.76]
E192 = [1.00, 1.01, 1.02, 1.04, 1.05, 1.06, 1.07, 1.09, 1.10, 1.11, 1.13, 1.14,
        1.15, 1.17, 1.18, 1.20, 1.21, 1.23, 1.24, 1.26, 1.27, 1.29, 1.30, 1.32,
        1.33, 1.35, 1.37, 1.38, 1.40, 1.42, 1.43, 1.45, 1.47, 1.49, 1.50, 1.52,
        1.54, 1.56, 1.58, 1.60, 1.62, 1.64, 1.65, 1.67, 1.69, 1.72, 1.74, 1.76,
        1.78, 1.80, 1.82, 1.84, 1.87, 1.89, 1.91, 1.93, 1.96, 1.98, 2.00, 2.03,
        2.05, 2.08, 2.10, 2.13, 2.15, 2.18, 2.21, 2.23, 2.26, 2.29, 2.32, 2.34,
        2.37, 2.40, 2.43, 2.46, 2.49, 2.52, 2.55, 2.58, 2.61, 2.64, 2.67, 2.71,
        2.74, 2.77, 2.80, 2.84, 2.87, 2.91, 2.94, 2.98, 3.01, 3.05, 3.09, 3.12,
        3.16, 3.20, 3.24, 3.28, 3.32, 3.36, 3.40, 3.44, 3.48, 3.52, 3.57, 3.61,
        3.65, 3.70, 3.74, 3.79, 3.83, 3.88, 3.92, 3.97, 4.02, 4.07, 4.12, 4.17,
        4.22, 4.27, 4.32, 4.37, 4.42, 4.48, 4.53, 4.59, 4.64, 4.70, 4.75, 4.81,
        4.87, 4.93, 4.99, 5.05, 5.11, 5.17, 5.23, 5.30, 5.36, 5.42, 5.49, 5.56,
        5.62, 5.69, 5.76, 5.83, 5.90, 5.97, 6.04, 6.12, 6.19, 6.26, 6.34, 6.42,
        6.49, 6.57, 6.65, 6.73, 6.81, 6.90, 6.98, 7.06, 7.15, 7.23, 7.32, 7.41,
        7.50, 7.59, 7.68, 7.77, 7.87, 7.96, 8.06, 8.16, 8.25, 8.35, 8.45, 8.56,
        8.66, 8.76, 8.87, 8.98, 9.09, 9.20, 9.31, 9.42, 9.53, 9.65, 9.76, 9.88]

SERIES = {"e3": E3, "e6": E6, "e12": E12, "e24": E24,
          "e48": E48, "e96": E96, "e192": E192}


def _snap(series, x, mode="near"):
    if x <= 0:
        raise ValueError("E-series snapping needs a positive value")
    decade = math.floor(math.log10(x))
    candidates = []
    for d in (decade - 1, decade, decade + 1):
        for v in series:
            candidates.append(v * (10.0 ** d))
    if mode == "up":
        cands = [c for c in candidates if c >= x * (1 - 1e-9)]
        return min(cands)
    if mode == "down":
        cands = [c for c in candidates if c <= x * (1 + 1e-9)]
        return max(cands)
    return min(candidates, key=lambda c: abs(math.log(c / x)))


def _dim_preserve(name):
    def rule(dims):
        need_str_no(name, dims)
        return dims[0]
    return rule


for _sname in ("e3", "e6", "e12", "e24", "e48", "e96", "e192"):
    for _mode, _suffix, _what in (("near", "", "nearest"), ("up", "_up", "next higher"),
                                  ("down", "_down", "next lower")):
        _fn = (lambda s, m: lambda x: _snap(SERIES[s], x, m))(_sname, _mode)
        _full = _sname + _suffix
        reg(_full, 1, _dim_preserve(_full), _fn, "%s(x)" % _full,
            "Snap to the %s IEC 60063 %s value. Dimension is preserved, so it "
            "works for resistors, capacitors and inductors alike." % (_what, _sname.upper()),
            "eseries")

NUMFUNCS = {k: v["fn"] for k, v in REGISTRY.items()}


# ==========================================================================
# Declared validity ranges.
#
# Every empirical or curve-fit model has a domain outside which it is simply
# wrong.  A tool that silently extrapolates is worse than no tool, because it
# launders a guess into a number with four significant figures.  Each
# predicate below returns None when the arguments are inside the published
# domain, or a sentence explaining the violation.  The engine evaluates these
# at nominal AND at every corner, and a claim that depends on an out-of-domain
# model can never resolve PASS - only UNKNOWN.
# ==========================================================================

def _v_ipc2221(current, delta_t, thickness_m, external=1.0):
    msgs = []
    if not (0 < current <= 35.0):
        msgs.append("IPC-2221 charts cover roughly 0-35 A; got %.1f A" % current)
    if not (1.0 <= delta_t <= 100.0):
        msgs.append("temperature rise outside the 1-100 K chart range (%.1f K)" % delta_t)
    th_oz = thickness_m / 3.4798e-5
    if not (0.4 <= th_oz <= 3.2):
        msgs.append("copper weight %.2f oz is outside the 0.5-3 oz chart range" % th_oz)
    return "; ".join(msgs) or None


def _v_microstrip(w, h, er):
    if h <= 0 or w <= 0:
        return "width and dielectric height must be positive"
    u = w / h
    msgs = []
    if not (0.05 <= u <= 20.0):
        msgs.append("w/h = %.3f is outside the Hammerstad fit range 0.05-20" % u)
    if not (1.0 <= er <= 16.0):
        msgs.append("er = %.2f is outside the fit range 1-16" % er)
    return "; ".join(msgs) or None


def _v_stripline(w, b, t, er):
    if b <= 0 or w <= 0:
        return "width and plate spacing must be positive"
    if t >= b:
        return "conductor thickness must be less than the plate spacing"
    msgs = []
    if not (0.05 <= w / b <= 10.0):
        msgs.append("w/b = %.3f is outside the usual 0.05-10 range" % (w / b))
    if not (1.0 <= er <= 16.0):
        msgs.append("er = %.2f is outside the fit range 1-16" % er)
    return "; ".join(msgs) or None


def _v_mlcc(v_dc, v_rated, dielectric, case):
    if v_rated <= 0:
        return "rated voltage must be positive"
    if v_dc > v_rated:
        return ("applied DC bias %.2f V exceeds the %.2f V rating - the part is "
                "outside its ratings, never mind its bias curve" % (v_dc, v_rated))
    if v_dc / v_rated > 1.0:
        return "bias ratio above 1.0 is outside the model"
    d = str(dielectric).upper().replace("-", "").replace(" ", "")
    known = ("C0G", "NP0", "COG", "CLASS1", "X7R", "X5R", "X6S", "X7S", "Y5V", "Z5U")
    if not any(d.startswith(k) for k in known):
        return ("dielectric %r is not in the model's table; the bias curve used "
                "is the generic Class-2 default" % dielectric)
    return None


def _v_mlcc_cap(c, v_dc, v_rated, diel, case):
    return _v_mlcc(v_dc, v_rated, diel, case)


def _v_duty(vin, vout, eff=1.0):
    if vin <= 0 or vout <= 0:
        return "converter voltages must be positive"
    if eff <= 0 or eff > 1.0:
        return "efficiency must be in (0, 1]"
    return None


def _v_buck_duty(vin, vout, eff=1.0):
    base = _v_duty(vin, vout, eff)
    if base:
        return base
    if vout > vin * eff:
        return ("a buck cannot produce %.3f V from %.3f V - duty would exceed 1"
                % (vout, vin))
    return None


def _v_boost_duty(vin, vout, eff=1.0):
    base = _v_duty(vin, vout, eff)
    if base:
        return base
    if vout < vin * eff:
        return ("a boost cannot produce %.3f V from %.3f V - duty would be negative"
                % (vout, vin))
    return None


def _v_buck_ripple_i(vin, vout, l, f):
    if l <= 0 or f <= 0:
        return "inductance and switching frequency must be positive"
    if vout >= vin:
        return "CCM buck ripple formula requires Vout < Vin"
    return None


def _v_ldo(vin, vout, iout, iq=0.0):
    if vout > vin:
        return ("an LDO cannot output %.3f V from %.3f V - it is in dropout"
                % (vout, vin))
    return None


def _v_positive(*args):
    for i, a in enumerate(args):
        if isinstance(a, (int, float)) and a <= 0:
            return "argument %d must be positive (got %g)" % (i + 1, a)
    return None


def _v_vswr(g):
    if abs(g) >= 1.0:
        return "reflection coefficient magnitude must be below 1 for a passive load"
    return None


def _v_ratio(x):
    if x <= 0:
        return "a power/amplitude ratio must be positive to take its logarithm"
    return None


def _v_efficiency(vin, vout):
    if vin <= 0:
        return "input voltage must be positive"
    return None


VALIDITY = {
    "ipc2221_width": _v_ipc2221,
    "microstrip_z0": _v_microstrip,
    "microstrip_eeff": _v_microstrip,
    "stripline_z0": _v_stripline,
    "mlcc_retention": _v_mlcc,
    "mlcc_cap": _v_mlcc_cap,
    "buck_duty": _v_buck_duty,
    "boost_duty": _v_boost_duty,
    "buck_ripple_i": _v_buck_ripple_i,
    "ldo_power": _v_ldo,
    "ldo_efficiency": _v_efficiency,
    "vswr_from_gamma": _v_vswr,
    "return_loss_db": _v_vswr,
    "db": _v_ratio,
    "db20": _v_ratio,
    "skin_depth": _v_positive,
    "lc_resonance": _v_positive,
    "rc_tau": _v_positive,
    "wavelength": _v_positive,
    "adc_lsb": lambda vref, bits: (
        "resolution must be at least 1 bit" if bits < 1 else None),
    "i2c_rp_max": _v_positive,
    "xtal_cext": lambda cl, cs: (
        "stray capacitance exceeds the crystal's load capacitance - no positive "
        "external capacitor solves this" if cs >= cl else None),
}

for _name, _pred in VALIDITY.items():
    if _name in REGISTRY:
        REGISTRY[_name]["validity"] = _pred


def validity_of(name):
    e = REGISTRY.get(name)
    return e.get("validity") if e else None
