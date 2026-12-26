package com.example.fieldnotes.ui

import androidx.lifecycle.ViewModel
import com.example.fieldnotes.data.Note
import com.example.fieldnotes.data.NotesRepository
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

data class SearchUiState(
    val query: String = "",
    val results: List<Note> = emptyList(),
    val error: Boolean = false,
)

class SearchViewModel(private val repository: NotesRepository) : ViewModel() {
    private val _state = MutableStateFlow(SearchUiState())
    val state: StateFlow<SearchUiState> = _state.asStateFlow()

    fun onQueryChange(query: String) {
        _state.value = _state.value.copy(query = query)
    }
}
