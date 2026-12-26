/*
 * Magic runtime: libm wrappers exposed as __sin/__cos/... intrinsics.
 */

#include <math.h>

double __sin(double x) { return sin(x); }
double __cos(double x) { return cos(x); }
double __tan(double x) { return tan(x); }
double __log(double x) { return log(x); }
double __log10(double x) { return log10(x); }
double __exp(double x) { return exp(x); }
double __sqrt(double x) { return sqrt(x); }
double __floor(double x) { return floor(x); }
double __ceil(double x) { return ceil(x); }
double __pow(double x, double y) { return pow(x, y); }
