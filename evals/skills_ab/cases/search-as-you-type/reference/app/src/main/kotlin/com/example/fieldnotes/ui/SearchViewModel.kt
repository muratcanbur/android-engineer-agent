package com.example.fieldnotes.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.example.fieldnotes.data.Note
import com.example.fieldnotes.data.NotesRepository
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class SearchUiState(
    val query: String = "",
    val results: List<Note> = emptyList(),
    val error: Boolean = false,
)

class SearchViewModel(private val repository: NotesRepository) : ViewModel() {
    private val _state = MutableStateFlow(SearchUiState())
    private var searchJob: Job? = null
    val state: StateFlow<SearchUiState> = _state.asStateFlow()

    fun onQueryChange(query: String) {
        searchJob?.cancel()
        _state.update { it.copy(query = query, error = false) }
        if (query.isBlank()) {
            _state.update { it.copy(results = emptyList()) }
            return
        }
        searchJob = viewModelScope.launch {
            try {
                val results = repository.search(query)
                _state.update { it.copy(results = results) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(results = emptyList(), error = true) }
            }
        }
    }
}
