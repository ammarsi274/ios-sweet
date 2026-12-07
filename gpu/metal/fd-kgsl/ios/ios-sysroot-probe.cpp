// C++ probe for the iOS header sysroot: the libc++ headers Mesa's C++ (a6xx, fdl, ir3, util) uses.
#include <algorithm>
#include <array>
#include <atomic>
#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <new>
#include <set>
#include <string>
#include <type_traits>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

static_assert(sizeof(std::string) == 24, "libc++ string");
static_assert(sizeof(std::vector<int>) == 24, "vector");
static_assert(sizeof(std::mutex) == 64, "std::mutex = pthread_mutex_t");

int main()
{
   std::vector<int> v{3, 1, 2};
   std::sort(v.begin(), v.end());
   std::map<std::string, int> m{{"a", 1}};
   std::printf("%d %d %f\n", v[0], m["a"], std::sqrt(2.0));
   return 0;
}
