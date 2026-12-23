#pragma once

#include <string>

namespace data {

bool Init();
bool Ready();

bool Player(std::string* tag, std::string* err);
bool Country(const std::string& tag, std::string* out, double* ms, std::string* err);

}  // namespace data
