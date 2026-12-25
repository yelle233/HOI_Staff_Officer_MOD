#pragma once

#include <string>

namespace data {

bool Init();
bool Ready();

bool Player(std::string* tag, std::string* err);
bool Country(const std::string& tag, std::string* out, double* ms, std::string* err);
bool CountryAny(const std::string& tag, std::string* out, double* ms, std::string* err);
bool WorldMeta(std::string* out, double* ms, std::string* err);
bool Provinces(const std::string& idsSpec, std::string* out, double* ms, std::string* err);
bool States(const std::string& idsSpec, std::string* out, double* ms, std::string* err);
bool WorldSection(const std::string& name, std::string* out, double* ms, std::string* err);

}  // namespace data
