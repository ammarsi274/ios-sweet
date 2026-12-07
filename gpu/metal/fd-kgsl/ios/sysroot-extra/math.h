/* math.h for the Nokia iOS header sysroot (written here: Apple's comes from the closed Libm).
 * Declarations of the C99/POSIX functions libsystem_m exports on the phone's iOS 27 (checked against
 * its symbols in the dyld cache, /root/fdk/libsystem_m.syms); classification uses clang builtins.
 * arm64 Darwin: long double is the same format as double; FLT_EVAL_METHOD is 0. */
#ifndef __MATH_H__
#define __MATH_H__
#ifndef __MATH__
#define __MATH__
#endif

#include <sys/cdefs.h>
#include <Availability.h>

__BEGIN_DECLS

typedef float  float_t;
typedef double double_t;

#define HUGE_VAL	__builtin_huge_val()
#define HUGE_VALF	__builtin_huge_valf()
#define HUGE_VALL	__builtin_huge_vall()
#define INFINITY	__builtin_inff()
#define NAN		__builtin_nanf("")

/* fpclassify results (Darwin's values) */
#define FP_NAN		1
#define FP_INFINITE	2
#define FP_ZERO		3
#define FP_NORMAL	4
#define FP_SUBNORMAL	5
#define FP_SUPERNORMAL	6
#define FP_FAST_FMA	1
#define FP_FAST_FMAF	1
#define FP_FAST_FMAL	1
#define FP_ILOGB0	(-2147483647 - 1)
#define FP_ILOGBNAN	(-2147483647 - 1)

#define MATH_ERRNO	1
#define MATH_ERREXCEPT	2
extern int __math_errhandling(void);
#define math_errhandling (__math_errhandling())

#define fpclassify(x)	__builtin_fpclassify(FP_NAN, FP_INFINITE, FP_NORMAL, FP_SUBNORMAL, FP_ZERO, x)
#define isnormal(x)	__builtin_isnormal(x)
#define isfinite(x)	__builtin_isfinite(x)
#define isinf(x)	__builtin_isinf(x)
#define isnan(x)	__builtin_isnan(x)
#define signbit(x)	__builtin_signbit(x)
#define isgreater(x, y)		__builtin_isgreater((x), (y))
#define isgreaterequal(x, y)	__builtin_isgreaterequal((x), (y))
#define isless(x, y)		__builtin_isless((x), (y))
#define islessequal(x, y)	__builtin_islessequal((x), (y))
#define islessgreater(x, y)	__builtin_islessgreater((x), (y))
#define isunordered(x, y)	__builtin_isunordered((x), (y))

#define __DRG_M3(r, n, ...) \
	extern r n(__VA_ARGS__); extern float n##f(__VA_ARGS__); extern long double n##l(__VA_ARGS__);
/* r f(x) for double/float/long double */
#define __DRG_M1(n) extern double n(double); extern float n##f(float); extern long double n##l(long double);
#define __DRG_M2(n) extern double n(double, double); extern float n##f(float, float); \
	extern long double n##l(long double, long double);

__DRG_M1(acos) __DRG_M1(asin) __DRG_M1(atan) __DRG_M2(atan2) __DRG_M1(cos) __DRG_M1(sin) __DRG_M1(tan)
__DRG_M1(acosh) __DRG_M1(asinh) __DRG_M1(atanh) __DRG_M1(cosh) __DRG_M1(sinh) __DRG_M1(tanh)
__DRG_M1(exp) __DRG_M1(exp2) __DRG_M1(expm1) __DRG_M1(log) __DRG_M1(log10) __DRG_M1(log2)
__DRG_M1(log1p) __DRG_M1(logb) __DRG_M1(cbrt) __DRG_M1(fabs) __DRG_M2(hypot) __DRG_M2(pow)
__DRG_M1(sqrt) __DRG_M1(erf) __DRG_M1(erfc) __DRG_M1(lgamma) __DRG_M1(tgamma) __DRG_M1(ceil)
__DRG_M1(floor) __DRG_M1(nearbyint) __DRG_M1(rint) __DRG_M1(round) __DRG_M1(trunc) __DRG_M2(fmod)
__DRG_M2(remainder) __DRG_M2(copysign) __DRG_M2(nextafter) __DRG_M2(fdim) __DRG_M2(fmax) __DRG_M2(fmin)

extern double modf(double, double *);
extern float modff(float, float *);
extern long double modfl(long double, long double *);
extern double ldexp(double, int);
extern float ldexpf(float, int);
extern long double ldexpl(long double, int);
extern double frexp(double, int *);
extern float frexpf(float, int *);
extern long double frexpl(long double, int *);
extern int ilogb(double);
extern int ilogbf(float);
extern int ilogbl(long double);
extern double scalbn(double, int);
extern float scalbnf(float, int);
extern long double scalbnl(long double, int);
extern double scalbln(double, long);
extern float scalblnf(float, long);
extern long double scalblnl(long double, long);
extern long lrint(double);
extern long lrintf(float);
extern long lrintl(long double);
extern long long llrint(double);
extern long long llrintf(float);
extern long long llrintl(long double);
extern long lround(double);
extern long lroundf(float);
extern long lroundl(long double);
extern long long llround(double);
extern long long llroundf(float);
extern long long llroundl(long double);
extern double remquo(double, double, int *);
extern float remquof(float, float, int *);
extern long double remquol(long double, long double, int *);
extern double nan(const char *);
extern float nanf(const char *);
extern long double nanl(const char *);
extern double nexttoward(double, long double);
extern float nexttowardf(float, long double);
extern long double nexttowardl(long double, long double);
extern double fma(double, double, double);
extern float fmaf(float, float, float);
extern long double fmal(long double, long double, long double);

/* Apple extensions present in libsystem_m */
extern float __exp10f(float);
extern double __exp10(double);
extern void __sincosf(float, float *, float *);
extern void __sincos(double, double *, double *);
extern float __cospif(float);
extern double __cospi(double);
extern float __sinpif(float);
extern double __sinpi(double);
extern float __tanpif(float);
extern double __tanpi(double);

/* XSI / BSD */
extern double j0(double);
extern double j1(double);
extern double jn(int, double);
extern double y0(double);
extern double y1(double);
extern double yn(int, double);
extern double scalb(double, double);
extern int signgam;
extern double lgamma_r(double, int *);
extern float lgammaf_r(float, int *);

#define M_E		2.71828182845904523536028747135266250
#define M_LOG2E		1.44269504088896340735992468100189214
#define M_LOG10E	0.434294481903251827651128918916605082
#define M_LN2		0.693147180559945309417232121458176568
#define M_LN10		2.30258509299404568401799145468436421
#define M_PI		3.14159265358979323846264338327950288
#define M_PI_2		1.57079632679489661923132169163975144
#define M_PI_4		0.785398163397448309615660845819875721
#define M_1_PI		0.318309886183790671537767526745028724
#define M_2_PI		0.636619772367581343075535053490057448
#define M_2_SQRTPI	1.12837916709551257389615890312154517
#define M_SQRT2		1.41421356237309504880168872420969808
#define M_SQRT1_2	0.707106781186547524400844362104849039
#define MAXFLOAT	0x1.fffffep+127f
#define FP_SNAN		FP_NAN
#define FP_QNAN		FP_NAN
#define HUGE		MAXFLOAT
#define X_TLOSS		1.41484755040568800000e+16
#define DOMAIN		1
#define SING		2
#define OVERFLOW	3
#define UNDERFLOW	4
#define TLOSS		5
#define PLOSS		6

#undef __DRG_M1
#undef __DRG_M2
#undef __DRG_M3

__END_DECLS
#endif /* __MATH_H__ */
